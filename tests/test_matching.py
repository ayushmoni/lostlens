import matching as m


def lbl(name, conf=95.0, parents=()):
    return {"name": name, "confidence": conf, "parents": list(parents), "aliases": []}


def item(id_, type_, **kw):
    base = {"id": id_, "type": type_, "status": "open", "createdAt": "2026-11-25T10:00:00Z"}
    base.update(kw)
    return base


def test_text_synonyms_map_to_canonical_terms():
    assert "bottle" in m.terms_from_text("Lost my blue Milton flask")
    assert "earphones" in m.terms_from_text("white AirPods case")
    assert "id card" in m.terms_from_text("my college ID card with lanyard")
    assert "glasses" in m.terms_from_text("black spectacles")


def test_colour_parsing():
    assert m.color_from_text("a navy blue bag") == "blue"
    assert m.color_from_text("silver keychain") == "grey"
    assert m.normalize_color("Gray") == "grey"
    assert m.color_from_text("nothing here") is None


def test_rekognition_labels_and_generic_downweight():
    terms = m.terms_from_labels([lbl("Water Bottle", 97), lbl("Indoors", 99), lbl("Plastic", 90)])
    assert terms["bottle"] > 0.9
    assert terms["~indoors"] < 0.15


def test_bottle_matches_bottle_not_phone():
    lost = item("l1", "lost", title="Blue water bottle", description="Milton, steel cap",
                color="blue", location="Library", lostOn="2026-11-25")
    found_bottle = item("f1", "found", labels=[lbl("Water Bottle", 96), lbl("Shaker", 70)],
                        color="blue", location="Library")
    found_phone = item("f2", "found", labels=[lbl("Mobile Phone", 98), lbl("Electronics", 99)],
                       color="black", location="Mess / canteen")
    ranked = m.rank_matches(lost, [found_phone, found_bottle], "lost")
    assert ranked and ranked[0]["item"]["id"] == "f1"
    assert ranked[0]["score"] >= 70
    assert all(r["item"]["id"] != "f2" for r in ranked)
    assert any("colour" in r.lower() for r in ranked[0]["reasons"])


def test_name_on_id_card_is_a_strong_signal():
    lost = item("l1", "lost", title="ID card", description="name Ayush Moni, CSE")
    found_other = item("f1", "found", labels=[lbl("Id Cards", 90)], ocrWords=["priya", "sharma"])
    found_mine = item("f2", "found", labels=[lbl("Id Cards", 90)], ocrWords=["ayush", "moni", "cse"])
    ranked = m.rank_matches(lost, [found_other, found_mine], "lost")
    assert ranked[0]["item"]["id"] == "f2"
    assert ranked[0]["score"] > ranked[1]["score"] + 15
    assert "Text on the item matches what you wrote" in ranked[0]["reasons"]


def test_found_before_lost_is_penalised():
    lost = item("l1", "lost", title="black umbrella", lostOn="2026-11-25", color="black")
    early = item("f1", "found", labels=[lbl("Umbrella")], color="black", createdAt="2026-11-10T08:00:00Z")
    later = item("f2", "found", labels=[lbl("Umbrella")], color="black", createdAt="2026-11-25T18:00:00Z")
    s_early, _ = m.score(m.build_profile(lost), m.build_profile(early))
    s_late, _ = m.score(m.build_profile(lost), m.build_profile(later))
    assert s_late - s_early == 20


def test_rank_from_found_side_uses_same_score():
    found = item("f1", "found", labels=[lbl("Umbrella")], color="black")
    lost = item("l1", "lost", title="umbrella", color="black")
    a = m.rank_matches(found, [lost], "found")[0]["score"]
    b = m.rank_matches(lost, [found], "lost")[0]["score"]
    assert a == b


def test_different_colour_lowers_score():
    lost = item("l1", "lost", title="umbrella", color="red")
    found = item("f1", "found", labels=[lbl("Umbrella")], color="black")
    same = item("f2", "found", labels=[lbl("Umbrella")], color="red")
    s1, _ = m.score(m.build_profile(lost), m.build_profile(found))
    s2, _ = m.score(m.build_profile(lost), m.build_profile(same))
    assert s2 - s1 == 20


def test_score_is_bounded():
    lost = item("l1", "lost", title="bottle bag phone keys", color="blue", location="Library",
                ocrWords=["ayush"], description="ayush")
    found = item("f1", "found", labels=[lbl("Bottle"), lbl("Bag"), lbl("Phone"), lbl("Key")],
                 color="blue", location="Library", ocrWords=["ayush", "moni"])
    s, _ = m.score(m.build_profile(lost), m.build_profile(found))
    assert 0 <= s <= 100
