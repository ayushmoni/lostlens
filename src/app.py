"""LostLens API: one Lambda behind an API Gateway HTTP API.

Routes
  GET  /                         web app (static files in ./static)
  GET  /static/<file>
  POST /api/upload-url           presigned S3 POST for a photo (max 6 MB, JPEG/PNG/WebP)
  POST /api/items                create a lost or found post (runs Rekognition)
  GET  /api/items?type=&q=       list recent posts
  GET  /api/items/<id>           one post + its best matches
  POST /api/items/<id>/responses "This is mine" / "I found it"
  GET  /api/items/<id>/responses poster only (X-Manage-Token)
  POST /api/items/<id>/resolve   poster only: mark returned
  GET  /api/stats
"""

from __future__ import annotations

import base64
import hashlib
import html
import json
import logging
import mimetypes
import os
import re
import secrets
import time
import uuid
from datetime import datetime, timedelta, timezone
from decimal import Decimal
from pathlib import Path

import boto3
from boto3.dynamodb.conditions import Key
from botocore.config import Config
from botocore.exceptions import ClientError

import matching

log = logging.getLogger()
log.setLevel(logging.INFO)

REGION = os.environ.get("AWS_REGION", "ap-south-1")
TABLE_NAME = os.environ.get("TABLE_NAME", "")
BUCKET_NAME = os.environ.get("BUCKET_NAME", "")
TOPIC_ARN = os.environ.get("TOPIC_ARN", "")
CAMPUS_NAME = os.environ.get("CAMPUS_NAME", "Our Campus")
RETENTION_DAYS = int(os.environ.get("RETENTION_DAYS", "60"))
NOTIFY_SCORE = int(os.environ.get("NOTIFY_SCORE", "60"))
MAX_UPLOAD_BYTES = 6 * 1024 * 1024

# Regional, virtual-host S3 URLs avoid the 307 redirect a brand-new bucket
# gives on the global endpoint (which breaks browser uploads).
_s3 = boto3.client(
    "s3", region_name=REGION,
    endpoint_url=f"https://s3.{REGION}.amazonaws.com",
    config=Config(signature_version="s3v4", s3={"addressing_style": "virtual"}),
)
_rek = boto3.client("rekognition", region_name=REGION)
_sns = boto3.client("sns", region_name=REGION)
_ddb = boto3.resource("dynamodb", region_name=REGION)

STATIC_DIR = Path(__file__).parent / "static"
KEY_RE = re.compile(r"^uploads/\d{4}/\d{2}/[0-9a-f]{32}\.(jpg|png|webp)$")
ID_RE = re.compile(r"^[0-9a-f]{12}$")
EMAIL_RE = re.compile(r"^[^@\s]{1,64}@[^@\s]{1,190}\.[a-zA-Z]{2,}$")
CONTENT_TYPES = {"image/jpeg": "jpg", "image/png": "png", "image/webp": "webp"}
BLOCKING_MODERATION = {
    "explicit nudity", "explicit", "nudity", "violence", "graphic violence",
    "visually disturbing", "hate symbols", "drugs", "drugs & tobacco",
}


def table():
    return _ddb.Table(TABLE_NAME)


# ---------------------------------------------------------------------------
# HTTP helpers
# ---------------------------------------------------------------------------

class HttpError(Exception):
    def __init__(self, status: int, message: str):
        super().__init__(message)
        self.status = status
        self.message = message


def _json_default(o):
    if isinstance(o, Decimal):
        return int(o) if o == o.to_integral_value() else float(o)
    if isinstance(o, set):
        return sorted(o)
    raise TypeError(type(o).__name__)


def respond(status: int, body, headers: dict | None = None) -> dict:
    h = {
        "Content-Type": "application/json",
        "Cache-Control": "no-store",
        "X-Content-Type-Options": "nosniff",
    }
    h.update(headers or {})
    return {"statusCode": status, "headers": h,
            "body": json.dumps(body, default=_json_default)}


def body_json(event) -> dict:
    raw = event.get("body") or "{}"
    if event.get("isBase64Encoded"):
        raw = base64.b64decode(raw).decode("utf-8")
    if len(raw) > 20_000:
        raise HttpError(413, "Request too large")
    try:
        data = json.loads(raw)
    except json.JSONDecodeError:
        raise HttpError(400, "Body must be JSON")
    if not isinstance(data, dict):
        raise HttpError(400, "Body must be a JSON object")
    return data


def clean(value, max_len: int) -> str:
    s = str(value or "").strip()
    s = re.sub(r"[\x00-\x08\x0b-\x1f\x7f]", "", s)
    return s[:max_len]


def now_iso() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def hash_token(token: str) -> str:
    return hashlib.sha256(token.encode()).hexdigest()


def to_decimal(obj):
    if isinstance(obj, float):
        return Decimal(str(round(obj, 2)))
    if isinstance(obj, dict):
        return {k: to_decimal(v) for k, v in obj.items()}
    if isinstance(obj, list):
        return [to_decimal(v) for v in obj]
    return obj


def from_decimal(obj):
    if isinstance(obj, Decimal):
        return int(obj) if obj == obj.to_integral_value() else float(obj)
    if isinstance(obj, dict):
        return {k: from_decimal(v) for k, v in obj.items()}
    if isinstance(obj, list):
        return [from_decimal(v) for v in obj]
    if isinstance(obj, set):
        return sorted(obj)
    return obj


# ---------------------------------------------------------------------------
# Static web app
# ---------------------------------------------------------------------------

def serve_static(path: str) -> dict:
    name = "index.html" if path in ("", "/", "/index.html") else path.removeprefix("/static/")
    if "/" in name or name.startswith(".") or not name:
        raise HttpError(404, "Not found")
    f = STATIC_DIR / name
    if not f.is_file():
        raise HttpError(404, "Not found")
    ctype = mimetypes.guess_type(name)[0] or "application/octet-stream"
    if name.endswith(".js"):
        ctype = "application/javascript"
    text = f.read_text("utf-8").replace("{{CAMPUS_NAME}}", html.escape(CAMPUS_NAME))
    return {
        "statusCode": 200,
        "headers": {
            "Content-Type": f"{ctype}; charset=utf-8",
            "Cache-Control": "public, max-age=300" if name != "index.html" else "no-cache",
            "X-Content-Type-Options": "nosniff",
            "Referrer-Policy": "same-origin",
        },
        "body": text,
    }


# ---------------------------------------------------------------------------
# Photos and Rekognition
# ---------------------------------------------------------------------------

def create_upload_url(data: dict) -> dict:
    ctype = data.get("contentType", "image/jpeg")
    if ctype not in CONTENT_TYPES:
        raise HttpError(400, "Photo must be JPEG, PNG or WebP")
    day = datetime.now(timezone.utc)
    key = f"uploads/{day:%Y}/{day:%m}/{uuid.uuid4().hex}.{CONTENT_TYPES[ctype]}"
    post = _s3.generate_presigned_post(
        Bucket=BUCKET_NAME, Key=key,
        Fields={"Content-Type": ctype},
        Conditions=[{"Content-Type": ctype}, ["content-length-range", 1, MAX_UPLOAD_BYTES]],
        ExpiresIn=300,
    )
    return {"key": key, "url": post["url"], "fields": post["fields"]}


def photo_url(key: str | None) -> str | None:
    if not key:
        return None
    return _s3.generate_presigned_url(
        "get_object", Params={"Bucket": BUCKET_NAME, "Key": key}, ExpiresIn=3600)


def analyse_photo(key: str) -> dict:
    """Run Rekognition on an uploaded photo. Raises HttpError if unsafe."""
    image = {"S3Object": {"Bucket": BUCKET_NAME, "Name": key}}

    mod = _rek.detect_moderation_labels(Image=image, MinConfidence=80)
    for m in mod.get("ModerationLabels", []):
        names = {(m.get("Name") or "").lower(), (m.get("ParentName") or "").lower()}
        if names & BLOCKING_MODERATION:
            _s3.delete_object(Bucket=BUCKET_NAME, Key=key)
            raise HttpError(422, "This photo was blocked by our safety check. "
                                 "Please take a photo of just the item.")

    lab = _rek.detect_labels(Image=image, MaxLabels=15, MinConfidence=60)
    labels = []
    has_person = False
    for l in lab.get("Labels", []):
        name = l.get("Name", "")
        if name in ("Person", "Human", "Face"):
            has_person = True
        labels.append({
            "name": name,
            "confidence": round(float(l.get("Confidence", 0)), 1),
            "parents": [p["Name"] for p in l.get("Parents", [])][:4],
            "aliases": [a["Name"] for a in l.get("Aliases", [])][:4],
        })

    text_lines: list[str] = []
    try:
        txt = _rek.detect_text(Image=image)
        text_lines = [t["DetectedText"] for t in txt.get("TextDetections", [])
                      if t.get("Type") == "LINE" and t.get("Confidence", 0) >= 80][:20]
    except ClientError as e:  # text is a bonus, never fail the post for it
        log.warning("detect_text failed: %s", e)

    return {
        "labels": labels,
        "ocrWords": sorted(matching.ocr_words(text_lines))[:40],
        "hasText": bool(text_lines),
        "hasPerson": has_person,
    }


# ---------------------------------------------------------------------------
# Items
# ---------------------------------------------------------------------------

PUBLIC_FIELDS = ("id", "type", "title", "description", "location", "color", "handover",
                 "lostOn", "createdAt", "status", "labels", "hasText", "hasPerson",
                 "responseCount")


def public_item(item: dict) -> dict:
    out = {k: from_decimal(item[k]) for k in PUBLIC_FIELDS if k in item}
    out["photoUrl"] = photo_url(item.get("photoKey"))
    out["tags"] = top_tags(item)
    return out


def top_tags(item: dict) -> list[str]:
    tags: list[str] = []
    for l in item.get("labels") or []:
        name = l.get("name", "")
        if name.lower() in matching.GENERIC_LABELS or name in tags:
            continue
        tags.append(name)
        if len(tags) == 6:
            break
    return tags


def get_item(item_id: str) -> dict:
    if not ID_RE.match(item_id or ""):
        raise HttpError(404, "Post not found")
    res = table().get_item(Key={"pk": f"ITEM#{item_id}", "sk": "META"})
    if "Item" not in res:
        raise HttpError(404, "Post not found")
    return from_decimal(res["Item"])


def recent_items(item_type: str, limit: int = 200) -> list[dict]:
    res = table().query(
        IndexName="gsi1",
        KeyConditionExpression=Key("gsi1pk").eq(f"TYPE#{item_type}"),
        ScanIndexForward=False, Limit=limit,
    )
    return [from_decimal(i) for i in res.get("Items", [])]


def find_matches(item: dict, limit: int = 5) -> list[dict]:
    other = "found" if item["type"] == "lost" else "lost"
    candidates = [c for c in recent_items(other) if c.get("status") == "open"]
    return matching.rank_matches(item, candidates, item["type"], limit=limit)


def create_item(data: dict, event: dict) -> dict:
    item_type = data.get("type")
    if item_type not in ("lost", "found"):
        raise HttpError(400, "type must be 'lost' or 'found'")

    title = clean(data.get("title"), 80)
    description = clean(data.get("description"), 500)
    location = clean(data.get("location"), 60)
    photo_key = clean(data.get("photoKey"), 200) or None
    color = matching.normalize_color(clean(data.get("color"), 20))
    handover = clean(data.get("handover"), 80)
    lost_on = clean(data.get("lostOn"), 10)
    alert_email = clean(data.get("alertEmail"), 254)

    if item_type == "found" and not photo_key:
        raise HttpError(400, "Please add a photo of the item you found")
    if item_type == "lost" and not (title or description):
        raise HttpError(400, "Tell us what you lost")
    if photo_key and not KEY_RE.match(photo_key):
        raise HttpError(400, "Invalid photo")
    if lost_on and not re.match(r"^\d{4}-\d{2}-\d{2}$", lost_on):
        raise HttpError(400, "Date must be YYYY-MM-DD")
    if alert_email and not EMAIL_RE.match(alert_email):
        raise HttpError(400, "That email address doesn't look right")

    analysis = {"labels": [], "ocrWords": [], "hasText": False, "hasPerson": False}
    if photo_key:
        try:
            _s3.head_object(Bucket=BUCKET_NAME, Key=photo_key)
        except ClientError:
            raise HttpError(400, "Photo upload didn't finish, please try again")
        analysis = analyse_photo(photo_key)

    if not title:
        tags = top_tags(analysis)
        title = (tags[0] if tags else "Item") + (" found" if item_type == "found" else " lost")

    item_id = uuid.uuid4().hex[:12]
    token = secrets.token_urlsafe(24)
    created = now_iso()
    item = {
        "pk": f"ITEM#{item_id}", "sk": "META",
        "gsi1pk": f"TYPE#{item_type}", "gsi1sk": f"{created}#{item_id}",
        "id": item_id, "type": item_type, "title": title, "description": description,
        "location": location, "color": color, "handover": handover,
        "lostOn": lost_on or None, "photoKey": photo_key, "createdAt": created,
        "status": "open", "responseCount": 0,
        "tokenHash": hash_token(token),
        "expiresAt": int(time.time()) + RETENTION_DAYS * 86400,
        **analysis,
    }
    item = {k: v for k, v in item.items() if v not in (None, "")}
    table().put_item(Item=to_decimal(item))
    table().update_item(
        Key={"pk": "STATS", "sk": "META"},
        UpdateExpression="ADD #t :one",
        ExpressionAttributeNames={"#t": item_type},
        ExpressionAttributeValues={":one": 1},
    )

    if alert_email:
        subscribe_alerts(item_id, alert_email)

    matches = find_matches(item)
    notify_matches(item, matches, event)

    return {
        "item": public_item(item),
        "manageToken": token,
        "matches": [match_view(m) for m in matches],
        "alertPending": bool(alert_email and TOPIC_ARN),
    }


def match_view(m: dict) -> dict:
    return {"item": public_item(m["item"]), "score": m["score"], "reasons": m["reasons"]}


def list_items(params: dict) -> dict:
    item_type = params.get("type", "found")
    if item_type not in ("lost", "found"):
        raise HttpError(400, "type must be 'lost' or 'found'")
    q = clean(params.get("q"), 60).lower()
    items = recent_items(item_type, limit=200)
    if q:
        words = set(matching.tokenize(q))
        q_terms = set(matching.terms_from_text(q))

        def hit(i: dict) -> bool:
            hay = " ".join([i.get("title", ""), i.get("description", ""), i.get("location", ""),
                            i.get("color", "") or ""] +
                           [l["name"] for l in i.get("labels", [])]).lower()
            prof = set(matching.build_profile(i)["terms"])
            return bool(q_terms & prof) or all(w in hay for w in words)
        items = [i for i in items if hit(i)]
    return {"items": [public_item(i) for i in items[:60]]}


def item_detail(item_id: str) -> dict:
    item = get_item(item_id)
    matches = find_matches(item) if item.get("status") == "open" else []
    return {"item": public_item(item), "matches": [match_view(m) for m in matches]}


def check_token(item: dict, event: dict) -> None:
    headers = {k.lower(): v for k, v in (event.get("headers") or {}).items()}
    token = headers.get("x-manage-token", "")
    if not token or not secrets.compare_digest(hash_token(token), item.get("tokenHash", "")):
        raise HttpError(403, "Only the person who posted this can do that")


def add_response(item_id: str, data: dict, event: dict) -> dict:
    item = get_item(item_id)
    if item.get("status") != "open":
        raise HttpError(409, "This post is already closed")
    name = clean(data.get("name"), 60)
    contact = clean(data.get("contact"), 120)
    message = clean(data.get("message"), 500)
    if not name or not contact:
        raise HttpError(400, "Please add your name and how to reach you")
    if item["type"] == "found" and len(message) < 10:
        raise HttpError(400, "Describe something only the owner would know "
                             "(a sticker, scratch, what's inside)")
    rid = uuid.uuid4().hex[:12]
    table().put_item(Item={
        "pk": f"ITEM#{item_id}", "sk": f"RESP#{now_iso()}#{rid}",
        "id": rid, "name": name, "contact": contact, "message": message,
        "createdAt": now_iso(),
        "expiresAt": int(time.time()) + RETENTION_DAYS * 86400,
    })
    table().update_item(Key={"pk": f"ITEM#{item_id}", "sk": "META"},
                        UpdateExpression="ADD responseCount :one",
                        ExpressionAttributeValues={":one": 1})
    what = "Someone says this is theirs" if item["type"] == "found" else "Someone may have found it"
    publish(item_id, f"[LostLens] {what}: {item.get('title')}",
            f"{what}: \"{item.get('title')}\".\n\n"
            f"Open your post to see how to reach them:\n{app_url(event)}#/item/{item_id}\n\n"
            "(For your safety, contact details are only shown on the site.)")
    return {"ok": True}


def list_responses(item_id: str, event: dict) -> dict:
    item = get_item(item_id)
    check_token(item, event)
    res = table().query(KeyConditionExpression=Key("pk").eq(f"ITEM#{item_id}") &
                        Key("sk").begins_with("RESP#"))
    return {"responses": [
        {k: r.get(k) for k in ("id", "name", "contact", "message", "createdAt")}
        for r in res.get("Items", [])
    ]}


def resolve_item(item_id: str, event: dict) -> dict:
    item = get_item(item_id)
    check_token(item, event)
    if item.get("status") != "returned":
        table().update_item(Key={"pk": f"ITEM#{item_id}", "sk": "META"},
                            UpdateExpression="SET #s = :r, resolvedAt = :t",
                            ExpressionAttributeNames={"#s": "status"},
                            ExpressionAttributeValues={":r": "returned", ":t": now_iso()})
        table().update_item(Key={"pk": "STATS", "sk": "META"},
                            UpdateExpression="ADD reunited :one",
                            ExpressionAttributeValues={":one": 1})
    return {"ok": True, "status": "returned"}


def stats() -> dict:
    res = table().get_item(Key={"pk": "STATS", "sk": "META"})
    s = from_decimal(res.get("Item", {}))
    return {"found": s.get("found", 0), "lost": s.get("lost", 0),
            "reunited": s.get("reunited", 0), "campus": CAMPUS_NAME}


# ---------------------------------------------------------------------------
# Notifications (SNS, with per-post filter policies)
# ---------------------------------------------------------------------------

def app_url(event: dict) -> str:
    domain = (event.get("requestContext") or {}).get("domainName", "")
    return f"https://{domain}/" if domain else "/"


def subscribe_alerts(item_id: str, email: str) -> None:
    if not TOPIC_ARN:
        return
    try:
        _sns.subscribe(
            TopicArn=TOPIC_ARN, Protocol="email", Endpoint=email,
            Attributes={"FilterPolicy": json.dumps({"itemId": [item_id]})},
        )
    except ClientError as e:
        log.warning("subscribe failed: %s", e)


def publish(item_id: str, subject: str, message: str) -> None:
    if not TOPIC_ARN:
        return
    try:
        _sns.publish(
            TopicArn=TOPIC_ARN, Subject=subject[:99], Message=message,
            MessageAttributes={"itemId": {"DataType": "String", "StringValue": item_id}},
        )
    except ClientError as e:
        log.warning("publish failed: %s", e)


def notify_matches(new_item: dict, matches: list[dict], event: dict) -> None:
    """When a new post strongly matches an existing one, tell that post's owner."""
    for m in matches:
        if m["score"] < NOTIFY_SCORE:
            continue
        other = m["item"]
        if new_item["type"] == "found":
            subject = f"[LostLens] Possible match for your lost {other.get('title')}"
        else:
            subject = f"[LostLens] Someone is looking for the {other.get('title')} you found"
        publish(other["id"], subject,
                f"{subject.removeprefix('[LostLens] ')} ({m['score']}% match).\n\n"
                f"Why: {'; '.join(m['reasons']) or 'similar item'}\n\n"
                f"Take a look: {app_url(event)}#/item/{new_item['id']}")


# ---------------------------------------------------------------------------
# Router
# ---------------------------------------------------------------------------

def route(event: dict) -> dict:
    http = (event.get("requestContext") or {}).get("http", {})
    method = http.get("method", "GET").upper()
    path = event.get("rawPath") or http.get("path") or "/"
    params = event.get("queryStringParameters") or {}

    if method == "GET" and (path in ("/", "/index.html") or path.startswith("/static/")):
        return serve_static(path)
    if path == "/favicon.ico":
        return serve_static("/static/favicon.svg")

    parts = [p for p in path.split("/") if p]
    if not parts or parts[0] != "api":
        raise HttpError(404, "Not found")
    parts = parts[1:]

    if parts == ["stats"] and method == "GET":
        return respond(200, stats())
    if parts == ["upload-url"] and method == "POST":
        return respond(200, create_upload_url(body_json(event)))
    if parts == ["items"] and method == "GET":
        return respond(200, list_items(params))
    if parts == ["items"] and method == "POST":
        return respond(201, create_item(body_json(event), event))
    if len(parts) == 2 and parts[0] == "items" and method == "GET":
        return respond(200, item_detail(parts[1]))
    if len(parts) == 3 and parts[0] == "items" and parts[2] == "responses":
        if method == "POST":
            return respond(201, add_response(parts[1], body_json(event), event))
        if method == "GET":
            return respond(200, list_responses(parts[1], event))
    if len(parts) == 3 and parts[0] == "items" and parts[2] == "resolve" and method == "POST":
        return respond(200, resolve_item(parts[1], event))
    raise HttpError(404, "Not found")


def handler(event, context):
    try:
        return route(event)
    except HttpError as e:
        return respond(e.status, {"error": e.message})
    except ClientError as e:
        log.exception("AWS error")
        code = e.response.get("Error", {}).get("Code", "")
        if code in ("InvalidImageFormatException", "ImageTooLargeException",
                    "InvalidS3ObjectException"):
            return respond(400, {"error": "We couldn't read that photo. Try a JPEG under 5 MB."})
        return respond(500, {"error": "Something went wrong on our side. Please try again."})
    except Exception:
        log.exception("Unhandled error")
        return respond(500, {"error": "Something went wrong on our side. Please try again."})
