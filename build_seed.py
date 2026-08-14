import json
import os
import re

ROOT = os.path.dirname(os.path.abspath(__file__))
WORDS_EN = os.path.join(ROOT, "words_en.json")
TR_PATH = os.path.join(ROOT, "data", "tr_map.json")
OUT_PATH = os.path.join(ROOT, "data", "words.json")

GARBAGE = {"", "b", "n.", "adj.", "v.", "adv.", "prep.", "n"}

POS_OVERRIDES = {
    ("can", "modal v"): "yapabilmek, -ebilmek",
    ("can", "n"): "kutu, teneke kutu",
    ("close", "v"): "kapatmak",
    ("close", "adj"): "yakın",
    ("live", "v"): "yaşamak",
    ("live", "adj"): "canlı (yayın/konser)",
    ("ring", "n"): "yüzük, halka",
    ("ring", "v"): "çalmak (zil)",
    ("tear", "v"): "yırtmak",
    ("tear", "n"): "gözyaşı",
    ("wind", "n"): "rüzgar",
    ("wind", "v"): "sarmak, kıvrılmak",
}


def key_of(word):
    english = (word.get("english") or "").strip()
    sense = (word.get("sense") or "").strip()
    return f"{english}|{sense}" if sense else english


def clean_english(text):
    text = re.sub(r"\s+noun\.?$", "", text.strip())
    return text


def main():
    words = json.load(open(WORDS_EN, encoding="utf-8"))
    tr_map = json.load(open(TR_PATH, encoding="utf-8"))
    out = []
    missing = []
    for word in words:
        original = word["english"]
        english = clean_english(original)
        if english.lower() in GARBAGE:
            continue
        word["english"] = english
        key = key_of(word)
        turkish = POS_OVERRIDES.get((english, word.get("pos") or ""))
        turkish = (
            turkish
            or tr_map.get(key)
            or tr_map.get(english)
            or tr_map.get(original)
        )
        if not turkish or turkish == "-":
            missing.append(key)
            continue
        out.append(
            {
                "english": english,
                "turkish": turkish,
                "level": word["level"],
                "pos": word.get("pos") or "",
                "sense": word.get("sense") or "",
            }
        )
    os.makedirs(os.path.dirname(OUT_PATH), exist_ok=True)
    json.dump(out, open(OUT_PATH, "w", encoding="utf-8"), ensure_ascii=False, indent=2)
    print(f"wrote {len(out)} words, missing {len(missing)}")
    if missing:
        print("\n".join(missing[:40]))


if __name__ == "__main__":
    main()
