"""Select local OCR passes per line. No page or file name is used as a hint."""
from __future__ import annotations

from collections import Counter, defaultdict
import re
import unicodedata

from . import tesseract as tess
from .language_hint import guess
from .vertical_ocr import refine_vertical

_SCRIPT_PACKS = {
    "hangul": "kor", "arabic": "ara", "thai": "tha", "hebrew": "heb",
    "devanagari": "hin", "cyrillic": "rus", "kana": "jpn",
}
_SCRIPTS = {
    "rus": "CYRILLIC", "ukr": "CYRILLIC", "kor": "HANGUL", "ara": "ARABIC",
    "tha": "THAI", "heb": "HEBREW", "hin": "DEVANAGARI",
}
_EAST = ("jpn", "chi_sim", "chi_tra")
_CODES = {"jpn": "ja", "chi_sim": "zh", "chi_tra": "zh-Hant", "kor": "ko",
          "rus": "ru", "ukr": "uk", "ara": "ar", "tha": "th", "heb": "he", "hin": "hi"}
_NOISE = re.compile(r"[|\\_{}\[\]<>~^]")
_CASE = re.compile(r"[a-z][A-Z]|[A-Z][a-z][A-Z]|[a-zA-Z]\d[a-zA-Z]")


def _key(text):
    return "".join(c for c in unicodedata.normalize("NFKC", text).casefold() if c.isalnum())


def _routes(line, packs):
    from .cli import PACKS

    text, score = line["text"], line["confidence"]
    script, prior = line.get("_script", ("", 0.))
    x, y, r, b = line["box"]
    if "_column" in line or r-x < (b-y)*1.28 or "quad" in line:
        return set()
    letters = sum(c.isalpha() for c in text)
    collapsed = (r-x) / (b-y) >= max(2.5, 1.54 * letters)
    if not letters and not collapsed:
        return set()
    if score > .85 and not letters and _key(text):
        return set()
    code, strength = guess(text)
    routes = set()
    if tess._HAN.search(text) or tess._KANA.search(text) or (script in ("han", "kana") and collapsed):
        if tess._KANA.search(text) and score >= .85:
            routes.add("jpn")
        elif code in ("zh", "zh-Hant") and strength >= .85 and score >= .8 and not collapsed:
            routes.add(PACKS[code.casefold()])
        else:
            routes.update(_EAST)
    if script in _SCRIPT_PACKS and (prior >= .62 or (collapsed and prior >= .22)):
        routes.add(_SCRIPT_PACKS[script])
    if collapsed and score < .62:
        routes.add("kor")
        if not letters and script not in ("han", "kana", "hangul"):
            routes.update(("rus", "eng"))
    if tess._latin_hint(text) and letters:
        if ((not code and score < .88) or script == "cyrillic"
                or (_CASE.search(text) and (strength < .75 or score < .80))):
            routes.update(("rus", "eng"))
    if code and code not in ("en", "mixed", "zh", "zh-Hant", "ja") and code in PACKS:
        routes.add(PACKS[code])
    if "rus" in routes:
        routes.add("ukr")
    return routes & packs


def _quality(pack, text, score, line):
    letters = [c for c in text if c.isalpha()]
    if not letters or not _key(text):
        return -1.
    adjusted = score - .13 * bool(_NOISE.search(text))
    if pack in _SCRIPTS:
        matching = sum(unicodedata.name(c, "").startswith(_SCRIPTS[pack]) for c in letters)
        if matching < len(letters) * .65:
            return -1.
    if pack in _EAST:
        if not tess._KANA.search(text) and not tess._HAN.search(text):
            return -1.
        if pack == "jpn" and not tess._KANA.search(text):
            adjusted -= .05
    if pack:
        script, prior = line.get("_script", ("", 0.))
        if pack == _SCRIPT_PACKS.get(script):
            adjusted += .045 * prior
        code, strength = guess(text)
        if strength >= .73 and code == _CODES.get(pack):
            adjusted += .015
    elif tess._latin_hint(text) and _CASE.search(text):
        adjusted -= .1
    return adjusted


def _choose(line, candidates, previous=None):
    text, score = line["text"], line["confidence"]
    key = _key(text)
    # A higher score on the same capitals confirms an independent English read.
    # An unchanged score can also mean that the second pass abstained.
    confirmed = (previous is not None and .70 <= previous["confidence"] < score
                 and score >= .78 and len(key) >= 3 and key.isascii() and key.isalpha()
                 and text.isupper() and _key(previous["text"]) == key)
    best = _quality("", text, score, line)
    chosen = line
    for pack, reading in candidates:
        value, conf = reading["text"], reading["confidence"]
        if not value or conf < (.51 if not key else .64):
            continue
        strength = _quality(pack, value, conf, line)
        if strength <= best + (.025 if chosen is line else .0):
            continue
        if key and len(_key(value)) < .55 * len(key) and score >= .60:
            continue
        if (confirmed and pack in ("rus", "ukr") and conf < score + .13
                and guess(value)[1] < .55):
            continue
        if score >= .8 and pack in ("chi_sim", "chi_tra") and conf < score + .075:
            original = guess(text)[0]
            if original in ("zh", "zh-Hant") and original != _CODES[pack]:
                continue
        if _key(value) == key and pack in _EAST:
            # Punctuation is often cut at the very edge of the language-specific tile.
            value = text if text.endswith(("?", "!", "！", "？", "。")) else value
            value = re.sub(r"\s+([，。？！])", r"\1", value)
        best = strength
        chosen = dict(line, text=value, confidence=conf)
        if pack in _CODES:
            chosen.update(_lang=_CODES[pack], _certainty=conf)
    return chosen


def refine(image, lines):
    if not lines:
        return lines
    try:
        packs = set(tess.available_languages())
    except (OSError, RuntimeError, ValueError):
        return lines
    if not packs:
        return lines
    rows = refine_vertical(image, lines, packs)
    regular = [r for r in rows if "_column" not in r]
    if "eng" in packs:
        try:
            initial = tess.refine_capitals(image, regular)
        except (OSError, RuntimeError, ValueError):
            initial = regular
    else:
        initial = regular
    batches, choices = defaultdict(list), defaultdict(list)
    for row in initial:
        for pack in sorted(_routes(row, packs)):
            batches[pack].append(row)
    for pack, batch in batches.items():
        try:
            recognized = tess.recognize_lines(image, batch, pack, refine=pack == "eng")
        except (RuntimeError, OSError, ValueError):
            continue
        for row, reading in zip(batch, recognized):
            if (reading["text"], reading["confidence"]) != (row["text"], row["confidence"]):
                choices[row["id"]].append((pack, reading))
    selected = {row["id"]: _choose(row, choices[row["id"]], prior)
                for row, prior in zip(initial, regular)}
    return [selected.get(row["id"], row) for row in rows]


def page_hint(groups, scanned):
    """Weigh surviving, readable dialogue. An engine score alone isn't language evidence."""
    by_box = {tuple(row["box"]): row for row in scanned if "_lang" in row}
    weight, support = Counter(), Counter()
    for group in groups:
        text = group["source"]
        code, strength = guess(text)
        if not group.get("embedded"):
            votes = [by_box[tuple(b)] for b in group["boxes"] if tuple(b) in by_box]
            if votes and len({r["_lang"] for r in votes}) == 1:
                model = votes[0]["_lang"]
                if model == code:
                    strength = max(strength, min(.89, votes[0]["_certainty"] - .05))
                elif not code and model in ("ja", "zh", "zh-Hant") and len(_key(text)) >= 3:
                    code, strength = model, .48
            strength = min(strength, group["confidence"] + .08)
        if code and strength > .15:
            n = min(32, len(_key(text)))
            support[code] += strength * n
            weight[code] += n
    if not support:
        return None
    code, amount = support.most_common(1)[0]
    if not weight[code]:
        return None
    if len(support) > 1 and support.most_common(2)[1][1] >= amount * .32:
        return dict(code="mixed", confidence=round(sum(support.values()) / sum(weight.values()), 2))
    return dict(code=code, confidence=round(amount / weight[code], 2))
