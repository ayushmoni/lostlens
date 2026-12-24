"""Matching engine for LostLens.

Pure Python, no AWS calls, so it can be unit-tested anywhere.

Every post (lost or found) is turned into a "profile":
  * terms  - canonical object words with a weight 0..1
             (from Rekognition labels and from the text people type)
  * ocr    - words Rekognition read on the item (names, brands); used only
             for matching and never shown publicly
  * color  - a colour name, if known
  * location, timestamp

score(lost, found) returns 0..100 plus human-readable reasons, so the UI
can explain *why* two posts were matched.
"""

from __future__ import annotations

import math
import re
from datetime import datetime, timezone

# ---------------------------------------------------------------------------
# Vocabulary
# ---------------------------------------------------------------------------

# canonical term -> words that mean the same thing on a campus
SYNONYMS: dict[str, list[str]] = {
    "bottle": ["bottle", "water bottle", "flask", "sipper", "thermos", "tumbler", "shaker"],
    "phone": ["phone", "mobile", "mobile phone", "cell phone", "cellphone", "smartphone",
              "iphone", "android", "samsung", "redmi", "oneplus", "realme", "vivo", "oppo"],
    "earphones": ["earphones", "earphone", "headphones", "headphone", "earbuds", "earbud",
                  "airpods", "headset", "tws", "neckband", "earpods"],
    "laptop": ["laptop", "macbook", "computer", "pc", "chromebook"],
    "charger": ["charger", "adapter", "power bank", "powerbank", "cable", "usb cable",
                "charging cable", "plug"],
    "id card": ["id card", "id", "identity card", "college id", "student id", "badge",
                "lanyard", "card", "id badge", "access card"],
    "wallet": ["wallet", "purse", "billfold", "card holder", "cardholder"],
    "keys": ["keys", "key", "keychain", "key chain", "keyring", "key ring"],
    "umbrella": ["umbrella"],
    "bag": ["bag", "backpack", "bagpack", "rucksack", "handbag", "tote", "tote bag",
            "sling bag", "pouch", "duffel"],
    "glasses": ["glasses", "spectacles", "specs", "sunglasses", "eyeglasses", "goggles",
                "shades", "eyewear"],
    "watch": ["watch", "wristwatch", "smartwatch", "smart watch", "fitness band", "band"],
    "calculator": ["calculator", "scientific calculator", "casio"],
    "book": ["book", "textbook", "notebook", "notes", "diary", "register", "journal"],
    "jacket": ["jacket", "hoodie", "sweater", "sweatshirt", "coat", "blazer", "windcheater"],
    "shoes": ["shoes", "shoe", "footwear", "sneakers", "sneaker", "slippers", "chappal",
              "sandals", "flip flops", "boots"],
    "cap": ["cap", "hat", "beanie"],
    "pen": ["pen", "pencil", "pencil box", "pencil case", "stationery", "geometry box"],
    "jewellery": ["jewellery", "jewelry", "ring", "chain", "necklace", "bracelet",
                  "earring", "earrings", "pendant"],
    "lunch box": ["lunch box", "tiffin", "lunchbox", "food container"],
    "mouse": ["mouse", "computer mouse"],
    "tablet": ["tablet", "ipad", "kindle", "e-reader"],
    "cycle": ["cycle", "bicycle", "bike"],
    "lab coat": ["lab coat", "apron"],
    "mug": ["mug", "cup"],
    "towel": ["towel", "handkerchief"],
}

# Rekognition label (lower case) -> canonical term.
# Rekognition names come from https://docs.aws.amazon.com/rekognition/latest/dg/labels.html
REKOGNITION_MAP: dict[str, str] = {
    "water bottle": "bottle", "bottle": "bottle", "shaker": "bottle", "jug": "bottle",
    "mobile phone": "phone", "phone": "phone", "cell phone": "phone", "iphone": "phone",
    "headphones": "earphones", "earbuds": "earphones",
    "laptop": "laptop", "computer": "laptop", "pc": "laptop", "notebook computer": "laptop",
    "adapter": "charger", "cable": "charger", "plug": "charger",
    "id cards": "id card", "id card": "id card", "badge": "id card", "document": "id card",
    "license": "id card", "driving license": "id card", "passport": "id card",
    "wallet": "wallet", "purse": "wallet",
    "key": "keys", "keys": "keys",
    "umbrella": "umbrella", "canopy": "umbrella",
    "bag": "bag", "backpack": "bag", "handbag": "bag", "tote bag": "bag", "luggage": "bag",
    "glasses": "glasses", "sunglasses": "glasses", "goggles": "glasses",
    "wristwatch": "watch", "smart watch": "watch", "watch": "watch",
    "calculator": "calculator",
    "book": "book", "notebook": "book", "diary": "book", "publication": "book",
    "jacket": "jacket", "coat": "jacket", "sweatshirt": "jacket", "hoodie": "jacket",
    "sweater": "jacket", "blazer": "jacket",
    "shoe": "shoes", "sneaker": "shoes", "footwear": "shoes", "sandal": "shoes",
    "flip-flop": "shoes", "boot": "shoes",
    "cap": "cap", "hat": "cap", "baseball cap": "cap",
    "pen": "pen", "pencil": "pen", "pencil case": "pen",
    "jewelry": "jewellery", "ring": "jewellery", "necklace": "jewellery",
    "bracelet": "jewellery", "earring": "jewellery",
    "lunch box": "lunch box", "tin": "lunch box", "food container": "lunch box",
    "mouse": "mouse", "computer mouse": "mouse",
    "tablet computer": "tablet", "ipad": "tablet",
    "bicycle": "cycle",
    "lab coat": "lab coat",
    "cup": "mug", "mug": "mug",
    "towel": "towel",
}

# Labels Rekognition returns for almost everything. Kept, but nearly weightless.
GENERIC_LABELS = {
    "accessories", "electronics", "indoors", "outdoors", "text", "person", "human",
    "floor", "flooring", "hand", "finger", "furniture", "plastic", "wood", "table",
    "desk", "room", "nature", "background", "pattern", "rectangle", "label",
    "logo", "symbol", "number", "white board", "paper", "art", "graphics", "light",
    "lighting", "shadow", "clothing", "apparel", "home decor", "linen", "leather",
    "metal", "cylinder", "tape", "cosmetics", "device", "hardware", "screen",
    "monitor", "display", "file", "business card", "word", "page", "body part",
}

COLORS: dict[str, list[str]] = {
    "black": ["black", "dark"],
    "white": ["white", "cream", "off white", "off-white", "ivory"],
    "grey": ["grey", "gray", "silver", "metallic", "steel", "ash"],
    "red": ["red", "maroon", "crimson", "wine"],
    "orange": ["orange", "saffron"],
    "yellow": ["yellow", "golden", "gold", "mustard"],
    "green": ["green", "olive", "mint", "lime", "teal"],
    "blue": ["blue", "navy", "sky blue", "cyan", "turquoise", "aqua"],
    "purple": ["purple", "violet", "lavender", "magenta"],
    "pink": ["pink", "rose", "peach"],
    "brown": ["brown", "tan", "beige", "khaki", "wooden"],
}

STOPWORDS = set("""
a an the my me i it its is was were be been am are of in on at to for from with without
and or but near by this that these those some any one two lost found lose losing forgot
left please help someone somebody anyone if have has had do did done not no yes very
inside outside around about today yesterday morning evening night afternoon there here
item thing stuff kept keep piece small big large new old also just got get when where
which who whom whose what how why will would could should can may might than then
""".split())

# ---------------------------------------------------------------------------
# Text helpers
# ---------------------------------------------------------------------------

_WORD_RE = re.compile(r"[a-z0-9][a-z0-9\-']*")


def _stem(word: str) -> str:
    if len(word) > 4 and word.endswith("ies"):
        return word[:-3] + "y"
    if len(word) > 3 and word.endswith("s") and not word.endswith("ss"):
        return word[:-1]
    return word


def tokenize(text: str) -> list[str]:
    words = _WORD_RE.findall((text or "").lower())
    return [_stem(w.strip("'-")) for w in words if w not in STOPWORDS and len(w) > 1]


def _phrase_index() -> dict[str, str]:
    idx: dict[str, str] = {}
    for canon, words in SYNONYMS.items():
        for w in words:
            idx[" ".join(_stem(p) for p in w.split())] = canon
    return idx


_PHRASES = _phrase_index()
_MAX_PHRASE = max(len(p.split()) for p in _PHRASES)

_COLOR_INDEX = {w: c for c, words in COLORS.items() for w in words}


def terms_from_text(text: str) -> dict[str, float]:
    """Canonical object terms a person mentioned. Weight 1.0 (they said it)."""
    toks = tokenize(text)
    found: dict[str, float] = {}
    i = 0
    while i < len(toks):
        matched = False
        for n in range(min(_MAX_PHRASE, len(toks) - i), 0, -1):
            phrase = " ".join(toks[i:i + n])
            if phrase in _PHRASES:
                found[_PHRASES[phrase]] = 1.0
                i += n
                matched = True
                break
        if not matched:
            i += 1
    return found


def color_from_text(text: str) -> str | None:
    low = (text or "").lower()
    # longest colour words first so "sky blue" beats "blue"
    for word in sorted(_COLOR_INDEX, key=len, reverse=True):
        if re.search(r"\b" + re.escape(word) + r"\b", low):
            return _COLOR_INDEX[word]
    return None


def normalize_color(value: str | None) -> str | None:
    if not value:
        return None
    v = value.strip().lower()
    if v in COLORS:
        return v
    return _COLOR_INDEX.get(v)


# ---------------------------------------------------------------------------
# Rekognition helpers
# ---------------------------------------------------------------------------

def terms_from_labels(labels: list[dict]) -> dict[str, float]:
    """labels: [{"name": "Bottle", "confidence": 97.1, "parents": [...], "aliases": [...]}]"""
    terms: dict[str, float] = {}

    def add(term: str, w: float) -> None:
        if w > terms.get(term, 0.0):
            terms[term] = w

    for lab in labels:
        conf = float(lab.get("confidence", 0)) / 100.0
        names = [lab.get("name", "")] + list(lab.get("aliases", []) or [])
        for raw in names:
            name = (raw or "").lower().strip()
            if not name:
                continue
            if name in REKOGNITION_MAP:
                add(REKOGNITION_MAP[name], conf)
            elif name in _PHRASES:
                add(_PHRASES[name], conf)
            elif " ".join(_stem(p) for p in name.split()) in _PHRASES:
                add(_PHRASES[" ".join(_stem(p) for p in name.split())], conf)
            elif name in GENERIC_LABELS:
                add("~" + name, conf * 0.1)   # "~" marks generic, tiny weight
            else:
                add(name, conf * 0.6)         # unknown but specific: medium weight
        for parent in lab.get("parents", []) or []:
            p = (parent or "").lower()
            if p in REKOGNITION_MAP:
                add(REKOGNITION_MAP[p], conf * 0.8)
    return terms


def ocr_words(text_detections: list[str]) -> set[str]:
    words: set[str] = set()
    for line in text_detections:
        for w in tokenize(line):
            if len(w) >= 3 and not w.isdigit():
                words.add(w)
            elif w.isdigit() and len(w) >= 4:      # roll numbers, phone tails
                words.add(w)
    return words


# ---------------------------------------------------------------------------
# Profiles and scoring
# ---------------------------------------------------------------------------

def build_profile(item: dict) -> dict:
    """Build a matching profile from a stored item dict."""
    text = " ".join(str(item.get(k) or "") for k in ("title", "description"))
    terms = terms_from_labels(item.get("labels") or [])
    for t, w in terms_from_text(text).items():
        terms[t] = max(terms.get(t, 0.0), w)
    color = normalize_color(item.get("color")) or color_from_text(text)
    return {
        "terms": terms,
        "ocr": set(item.get("ocrWords") or []),
        "words": set(tokenize(text)),
        "color": color,
        "location": (item.get("location") or "").strip().lower(),
        "when": _parse_time(item.get("lostOn") or item.get("createdAt")),
    }


def _parse_time(value) -> datetime | None:
    if not value:
        return None
    try:
        s = str(value).replace("Z", "+00:00")
        dt = datetime.fromisoformat(s)
        if dt.tzinfo is None:
            dt = dt.replace(tzinfo=timezone.utc)
        return dt
    except ValueError:
        return None


def _display(term: str) -> str:
    return term.lstrip("~")


def score(lost: dict, found: dict) -> tuple[int, list[str]]:
    """Score a lost profile against a found profile. Returns (0..100, reasons)."""
    reasons: list[str] = []
    points = 0.0

    # 1. What the object is (0..55)
    lt, ft = lost["terms"], found["terms"]
    shared = set(lt) & set(ft)
    if shared:
        overlap = sum(math.sqrt(lt[t] * ft[t]) for t in shared)
        specific = [t for t in shared if not t.startswith("~")]
        denom = max(1.0, min(
            sum(w for t, w in lt.items() if not t.startswith("~")),
            sum(w for t, w in ft.items() if not t.startswith("~")),
        ))
        object_score = min(1.0, overlap / denom)
        if specific:
            # one confident shared specific term is already a strong signal
            best = max(math.sqrt(lt[t] * ft[t]) for t in specific)
            object_score = max(object_score, 0.75 * best)
            top = sorted(specific, key=lambda t: -math.sqrt(lt[t] * ft[t]))[:2]
            reasons.append("Both look like: " + ", ".join(_display(t) for t in top))
        points += 55 * object_score

    # 2. Words read on the item (names, brands) vs words the owner typed (0..25)
    ocr_hits = found["ocr"] & lost["words"] if found["ocr"] else set()
    ocr_hits |= (lost["ocr"] & found["ocr"]) if lost["ocr"] and found["ocr"] else set()
    if ocr_hits:
        points += min(25.0, 15.0 + 5.0 * (len(ocr_hits) - 1))
        reasons.append("Text on the item matches what you wrote")

    # 3. Colour (-10..+10)
    if lost["color"] and found["color"]:
        if lost["color"] == found["color"]:
            points += 10
            reasons.append(f"Same colour: {found['color']}")
        else:
            points -= 10

    # 4. Place (0..10)
    if lost["location"] and found["location"] and lost["location"] == found["location"]:
        points += 10
        reasons.append(f"Same area: {found['location'].title()}")

    # 5. Time sanity: an item can't be found long before it was lost
    if lost["when"] and found["when"]:
        days = (lost["when"] - found["when"]).total_seconds() / 86400
        if days > 2:
            points -= 20

    return max(0, min(100, round(points))), reasons


def rank_matches(target: dict, candidates: list[dict], target_type: str,
                 min_score: int = 30, limit: int = 5) -> list[dict]:
    """Rank candidate items (opposite type) for a target item.

    Returns [{"item": candidate, "score": int, "reasons": [...]}], best first.
    """
    tp = build_profile(target)
    out = []
    for cand in candidates:
        if cand.get("id") == target.get("id"):
            continue
        cp = build_profile(cand)
        if target_type == "lost":
            s, why = score(tp, cp)
        else:
            s, why = score(cp, tp)
        if s >= min_score:
            out.append({"item": cand, "score": s, "reasons": why})
    out.sort(key=lambda m: -m["score"])
    return out[:limit]
