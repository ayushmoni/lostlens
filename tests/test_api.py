"""End-to-end API tests against mocked AWS (moto). Rekognition is faked."""
import importlib
import io
import json

import boto3
import pytest
from moto import mock_aws


class FakeRekognition:
    """Returns canned labels depending on the photo key we stored in `answers`."""

    def __init__(self):
        self.answers = {}
        self.unsafe = set()

    def detect_moderation_labels(self, Image, MinConfidence):
        key = Image["S3Object"]["Name"]
        if key in self.unsafe:
            return {"ModerationLabels": [{"Name": "Graphic Violence", "ParentName": "Violence",
                                          "Confidence": 95}]}
        return {"ModerationLabels": []}

    def detect_labels(self, Image, MaxLabels, MinConfidence):
        labels, _ = self.answers[Image["S3Object"]["Name"]]
        return {"Labels": [{"Name": n, "Confidence": c, "Parents": [], "Aliases": []}
                           for n, c in labels]}

    def detect_text(self, Image):
        _, text = self.answers[Image["S3Object"]["Name"]]
        return {"TextDetections": [{"DetectedText": t, "Type": "LINE", "Confidence": 99}
                                   for t in text]}


@pytest.fixture
def env(monkeypatch):
    with mock_aws():
        monkeypatch.setenv("TABLE_NAME", "items")
        monkeypatch.setenv("BUCKET_NAME", "photos-bucket")
        ddb = boto3.client("dynamodb", region_name="ap-south-1")
        ddb.create_table(
            TableName="items",
            AttributeDefinitions=[{"AttributeName": a, "AttributeType": "S"}
                                  for a in ("pk", "sk", "gsi1pk", "gsi1sk")],
            KeySchema=[{"AttributeName": "pk", "KeyType": "HASH"},
                       {"AttributeName": "sk", "KeyType": "RANGE"}],
            GlobalSecondaryIndexes=[{
                "IndexName": "gsi1",
                "KeySchema": [{"AttributeName": "gsi1pk", "KeyType": "HASH"},
                              {"AttributeName": "gsi1sk", "KeyType": "RANGE"}],
                "Projection": {"ProjectionType": "ALL"},
            }],
            BillingMode="PAY_PER_REQUEST",
        )
        s3 = boto3.client("s3", region_name="ap-south-1")
        s3.create_bucket(Bucket="photos-bucket",
                         CreateBucketConfiguration={"LocationConstraint": "ap-south-1"})
        topic = boto3.client("sns", region_name="ap-south-1").create_topic(Name="alerts")["TopicArn"]
        monkeypatch.setenv("TOPIC_ARN", topic)
        import app
        app = importlib.reload(app)
        fake = FakeRekognition()
        app._rek = fake
        published = []
        real_publish = app._sns.publish

        def spy(**kw):
            published.append(kw)
            return real_publish(**kw)
        monkeypatch.setattr(app._sns, "publish", spy)
        yield app, s3, fake, published


def call(app, method, path, body=None, headers=None, query=None):
    event = {
        "rawPath": path,
        "requestContext": {"http": {"method": method, "path": path},
                           "domainName": "abc.execute-api.ap-south-1.amazonaws.com"},
        "headers": headers or {},
        "queryStringParameters": query,
        "body": json.dumps(body) if body is not None else None,
    }
    res = app.handler(event, None)
    ctype = res["headers"].get("Content-Type", "")
    return res["statusCode"], (json.loads(res["body"]) if ctype.startswith("application/json") else res["body"])


def upload(app, s3, fake, labels, text=()):
    status, up = call(app, "POST", "/api/upload-url", {"contentType": "image/jpeg"})
    assert status == 200
    assert up["url"].startswith("https://photos-bucket.s3.ap-south-1.amazonaws.com")
    assert up["fields"]["key"] == up["key"]
    s3.put_object(Bucket="photos-bucket", Key=up["key"], Body=b"\xff\xd8fakejpeg")
    fake.answers[up["key"]] = (labels, list(text))
    return up["key"]


def test_serves_web_app(env):
    app, *_ = env
    status, html = call(app, "GET", "/")
    assert status == 200 and "LostLens" in html and "{{CAMPUS_NAME}}" not in html
    status, js = call(app, "GET", "/static/app.js")
    assert status == 200 and "hashchange" in js
    assert call(app, "GET", "/static/../app.py")[0] == 404


def test_full_flow_found_then_lost_then_claim(env):
    app, s3, fake, published = env

    key = upload(app, s3, fake, [("Water Bottle", 97.2), ("Indoors", 99.0), ("Shaker", 71)],
                 text=["MILTON", "AYUSH"])
    status, found = call(app, "POST", "/api/items", {
        "type": "found", "photoKey": key, "color": "blue", "location": "Library",
        "handover": "Library front desk"})
    assert status == 201, found
    fitem = found["item"]
    assert fitem["title"] == "Water Bottle found"
    assert "Water Bottle" in fitem["tags"] and "Indoors" not in fitem["tags"]
    assert fitem["hasText"] is True
    assert "ocrWords" not in fitem and "tokenHash" not in fitem and "photoKey" not in fitem
    assert fitem["photoUrl"].startswith("https://")
    found_token = found["manageToken"]

    status, lost = call(app, "POST", "/api/items", {
        "type": "lost", "title": "Blue Milton bottle", "description": "steel cap, name Ayush",
        "color": "blue", "location": "Library", "lostOn": "2026-11-25",
        "alertEmail": "student@example.com"})
    assert status == 201, lost
    assert lost["matches"], "the bottle should match"
    top = lost["matches"][0]
    assert top["item"]["id"] == fitem["id"] and top["score"] >= 80
    assert lost["alertPending"] is True
    # the finder's post gets an alert about the new lost report
    assert any(p["MessageAttributes"]["itemId"]["StringValue"] == fitem["id"] for p in published)

    status, detail = call(app, "GET", f"/api/items/{fitem['id']}")
    assert status == 200 and detail["matches"][0]["item"]["id"] == lost["item"]["id"]

    status, err = call(app, "POST", f"/api/items/{fitem['id']}/responses",
                       {"name": "Ayush", "contact": "room 214", "message": "short"})
    assert status == 400
    status, _ = call(app, "POST", f"/api/items/{fitem['id']}/responses",
                     {"name": "Ayush", "contact": "room 214",
                      "message": "Has a Naruto sticker near the cap"})
    assert status == 201

    assert call(app, "GET", f"/api/items/{fitem['id']}/responses")[0] == 403
    assert call(app, "GET", f"/api/items/{fitem['id']}/responses",
                headers={"X-Manage-Token": "wrong"})[0] == 403
    status, resp = call(app, "GET", f"/api/items/{fitem['id']}/responses",
                        headers={"x-manage-token": found_token})
    assert status == 200 and resp["responses"][0]["contact"] == "room 214"

    status, _ = call(app, "POST", f"/api/items/{fitem['id']}/resolve",
                     headers={"X-Manage-Token": found_token})
    assert status == 200
    status, s = call(app, "GET", "/api/stats")
    assert s == {"found": 1, "lost": 1, "reunited": 1, "campus": "Our Campus"}
    # returned items stop matching
    status, detail = call(app, "GET", f"/api/items/{lost['item']['id']}")
    assert detail["matches"] == []


def test_list_and_search(env):
    app, s3, fake, _ = env
    k1 = upload(app, s3, fake, [("Umbrella", 95)])
    k2 = upload(app, s3, fake, [("Mobile Phone", 98), ("Electronics", 99)])
    call(app, "POST", "/api/items", {"type": "found", "photoKey": k1, "color": "black"})
    call(app, "POST", "/api/items", {"type": "found", "photoKey": k2, "color": "black"})
    _, all_items = call(app, "GET", "/api/items", query={"type": "found"})
    assert len(all_items["items"]) == 2
    _, res = call(app, "GET", "/api/items", query={"type": "found", "q": "brolly umbrella"})
    assert [i["title"] for i in res["items"]] == ["Umbrella found"]
    _, res = call(app, "GET", "/api/items", query={"type": "found", "q": "smartphone"})
    assert [i["title"] for i in res["items"]] == ["Mobile Phone found"]


def test_validation_and_safety(env):
    app, s3, fake, _ = env
    assert call(app, "POST", "/api/items", {"type": "found"})[0] == 400
    assert call(app, "POST", "/api/items", {"type": "lost"})[0] == 400
    assert call(app, "POST", "/api/items", {"type": "x"})[0] == 400
    assert call(app, "POST", "/api/items", {"type": "found",
                                            "photoKey": "../../etc/passwd"})[0] == 400
    assert call(app, "POST", "/api/upload-url", {"contentType": "text/html"})[0] == 400
    assert call(app, "POST", "/api/items", {"type": "lost", "title": "x",
                                            "alertEmail": "nope"})[0] == 400
    # upload URL issued but nothing uploaded
    _, up = call(app, "POST", "/api/upload-url", {"contentType": "image/jpeg"})
    assert call(app, "POST", "/api/items", {"type": "found", "photoKey": up["key"]})[0] == 400
    # unsafe photo is rejected and deleted
    key = upload(app, s3, fake, [("Bottle", 90)])
    fake.unsafe.add(key)
    status, body = call(app, "POST", "/api/items", {"type": "found", "photoKey": key})
    assert status == 422
    assert s3.list_objects_v2(Bucket="photos-bucket", Prefix=key).get("KeyCount") == 0
    assert call(app, "GET", "/api/items/notanid")[0] == 404
    assert call(app, "GET", "/api/items/0123456789ab")[0] == 404
    assert call(app, "DELETE", "/api/items")[0] == 404
    # HTML in titles is stored as text (the UI only ever renders with textContent)
    status, body = call(app, "POST", "/api/items", {"type": "lost", "title": "<img src=x onerror=alert(1)>"})
    assert status == 201
