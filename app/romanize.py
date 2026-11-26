"""Turn any Devanagari that slips into the transcript into casual Hinglish Latin script.

Gemini's input transcription doesn't always follow the "Latin script only" instruction,
so we convert on the server, deterministically:  "बहुत अच्छा है" -> "bahut achchha hai".

Casual (WhatsApp-style) spelling, not academic transliteration: long vowels are not
doubled, and the silent inherent "a" is dropped at word end and in the usual
middle positions (करना -> karna, आदमी -> aadmi, बात -> baat).
"""
from __future__ import annotations

import re

VIRAMA = "्"
NUKTA = "़"

CONSONANTS = {
    "क": "k", "ख": "kh", "ग": "g", "घ": "gh", "ङ": "n",
    "च": "ch", "छ": "chh", "ज": "j", "झ": "jh", "ञ": "n",
    "ट": "t", "ठ": "th", "ड": "d", "ढ": "dh", "ण": "n",
    "त": "t", "थ": "th", "द": "d", "ध": "dh", "न": "n",
    "प": "p", "फ": "ph", "ब": "b", "भ": "bh", "म": "m",
    "य": "y", "र": "r", "ल": "l", "ळ": "l", "व": "v",
    "श": "sh", "ष": "sh", "स": "s", "ह": "h",
    # precomposed nukta letters
    "क़": "q", "ख़": "kh", "ग़": "gh", "ज़": "z", "ड़": "r", "ढ़": "rh", "फ़": "f", "य़": "y",
}
# consonant + combining nukta
NUKTA_FORMS = {"क": "q", "ख": "kh", "ग": "gh", "ज": "z", "ड": "r", "ढ": "rh", "फ": "f", "य": "y"}

VOWELS = {
    "अ": "a", "आ": "aa", "इ": "i", "ई": "ee", "उ": "u", "ऊ": "oo", "ऋ": "ri",
    "ए": "e", "ऐ": "ai", "ओ": "o", "औ": "au", "ऑ": "o", "ऍ": "e",
}
MATRAS = {
    "ा": "aa", "ि": "i", "ी": "i", "ु": "u", "ू": "u", "ृ": "ri",
    "े": "e", "ै": "ai", "ो": "o", "ौ": "au", "ॉ": "o", "ॅ": "e",
}
SIGNS = {"ं": "n", "ँ": "n", "ः": "h"}
DIGITS = {chr(0x0966 + i): str(i) for i in range(10)}
PUNCT = {"।": ".", "॥": "."}

DEVANAGARI = re.compile(r"[ऀ-ॿ]")
WORD = re.compile(r"[ऀ-ॿ]+")


def _word(w: str) -> str:
    # 1) split into units: (consonant, vowel or None for inherent 'a' or '' for virama) / standalone
    units: list[list] = []  # [kind, roman, vowel]
    i = 0
    while i < len(w):
        ch = w[i]
        if ch in CONSONANTS:
            roman = CONSONANTS[ch]
            if i + 1 < len(w) and w[i + 1] == NUKTA:
                roman = NUKTA_FORMS.get(ch, roman)
                i += 1
            vowel = None  # inherent schwa
            if i + 1 < len(w):
                nxt = w[i + 1]
                if nxt == VIRAMA:
                    vowel, i = "", i + 1
                elif nxt in MATRAS:
                    vowel, i = MATRAS[nxt], i + 1
            units.append(["C", roman, vowel])
        elif ch in VOWELS:
            units.append(["V", VOWELS[ch], None])
        elif ch in SIGNS:
            units.append(["S", SIGNS[ch], None])
        elif ch in DIGITS:
            units.append(["S", DIGITS[ch], None])
        elif ch in PUNCT:
            units.append(["S", PUNCT[ch], None])
        # anything else (nukta alone, rare signs) is dropped
        i += 1

    # 2) schwa deletion
    cons_idx = [k for k, u in enumerate(units) if u[0] == "C"]
    last_letter = max((k for k, u in enumerate(units) if u[0] in "CV"), default=-1)
    letters = [k for k, u in enumerate(units) if u[0] in "CV"]
    for k in cons_idx:
        u = units[k]
        if u[2] is not None:
            continue
        if k == last_letter and len(letters) > 1:
            u[2] = ""  # word-final: कल -> kal
            continue
        # medial: V C[a] C V  ->  drop the 'a'   (करना -> karna)
        pos = letters.index(k)
        if 0 < pos < len(letters) - 1:
            nxt = units[letters[pos + 1]]
            prev = units[letters[pos - 1]]
            prev_has_vowel = prev[0] == "V" or prev[2] not in ("",)
            next_has_vowel = nxt[0] == "C" and nxt[2] not in (None, "")
            if prev_has_vowel and next_has_vowel:
                u[2] = ""
        if u[2] is None:
            u[2] = "a"

    out = []
    for kind, roman, vowel in units:
        out.append(roman + (vowel or "") if kind == "C" else roman)
    s = "".join(out)
    s = re.sub(r"n(?=[pb])", "m", s)  # अंब -> amb
    if len(s) > 2 and s.endswith("aa"):
        s = s[:-1]  # final long a reads as "a": अच्छा -> achchha, but बात -> baat
    return s


def romanize(text: str) -> str:
    """Convert Devanagari words to Latin; leave everything else untouched."""
    if not text or not DEVANAGARI.search(text):
        return text
    return WORD.sub(lambda m: _word(m.group(0)), text)
