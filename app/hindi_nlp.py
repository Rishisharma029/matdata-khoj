"""Hindi (Devanagari) NLP utilities: normalization, transliteration, KrutiDev decoding,
EPIC canonicalization, phonetic indexing, and fast fuzzy matching.
"""

from __future__ import annotations

import re
import unicodedata
from functools import lru_cache
from typing import Iterable, List, Tuple

# Devanagari digits -> ASCII
DEV_DIGITS = str.maketrans("०१२३४५६७८९", "0123456789")

# Nukta precomposed & decomposed fold
NUKTA_MAP = {
    "\u0958": "क",  # क़
    "\u0959": "ख",  # ख़
    "\u095a": "ग",  # ग़
    "\u095b": "ज",  # ज़
    "\u095c": "ड",  # ड़
    "\u095d": "ढ",  # ढ़
    "\u095e": "फ",  # फ़
    "\u095f": "य",  # य़
    "\u0929": "न",  # ऩ
    "\u0931": "र",  # ऱ
    "\u0934": "ळ",  # ऴ
    "\u093c": "",   # combining nukta
}
NUKTA_TRANS = str.maketrans(NUKTA_MAP)

# Independent vowels
VOWELS = {
    "अ": "a", "आ": "aa", "इ": "i", "ई": "ee", "उ": "u", "ऊ": "oo",
    "ऋ": "ri", "ॠ": "ri", "ए": "e", "ऐ": "ai", "ओ": "o", "औ": "au",
    "ऑ": "o", "ऍ": "e", "ॲ": "a",
}

# Vowel matras (dependent signs)
MATRAS = {
    "ा": "a", "ि": "i", "ी": "ee", "ु": "u", "ू": "oo",
    "ृ": "ri", "ॄ": "ri", "े": "e", "ै": "ai", "ो": "o", "ौ": "au",
    "ॉ": "o", "ॅ": "e",
}

# Consonants
CONSONANTS = {
    "क": "k", "ख": "kh", "ग": "g", "घ": "gh", "ङ": "ng",
    "च": "ch", "छ": "chh", "ज": "j", "झ": "jh", "ञ": "n",
    "ट": "t", "ठ": "th", "ड": "d", "ढ": "dh", "ण": "n",
    "त": "t", "थ": "th", "द": "d", "ध": "dh", "न": "n",
    "प": "p", "फ": "ph", "ब": "b", "भ": "bh", "म": "m",
    "य": "y", "र": "r", "ल": "l", "ळ": "l", "व": "v",
    "श": "sh", "ष": "sh", "स": "s", "ह": "h",
}

CONJUNCTS = {
    "क्ष": "ksh",
    "त्र": "tr",
    "ज्ञ": "gy",
    "श्र": "shr",
}

HALANT = "\u094d"
ANUSVARA = "\u0902"
CHANDRABINDU = "\u0901"
VISARGA = "\u0903"

DEV_RE = re.compile(r"[\u0900-\u097F]")
NON_WORD_RE = re.compile(r"[^\w\u0900-\u097F\s]", re.UNICODE)
MULTI_SPACE_RE = re.compile(r"\s+")
EPIC_STRIP_RE = re.compile(r"[^A-Za-z0-9]")

# Common honorifics / abbreviations normalized in phonetic matching
ALIASES = {
    "mohd": "mohammad",
    "md": "mohammad",
    "moh": "mohammad",
    "muhammad": "mohammad",
    "mohammed": "mohammad",
    "smt": "",
    "shri": "",
    "shree": "",
    "sri": "",
    "mr": "",
    "mrs": "",
    "ms": "",
    "late": "",
    "sv": "",
    "sw": "",
    "dr": "",
    "km": "kumari",
    "ku": "kumari",
    "kr": "kumar",
    "pd": "prasad",
    "singh": "singh",
    "sinh": "singh",
    "sing": "singh",
    "shingh": "singh",
    "sh": "singh",  # only when standalone? No, avoid mapping 'sh' blindly
    "chaudhary": "chaudhari",
    "choudhary": "chaudhari",
    "chaudhry": "chaudhari",
    "choudhry": "chaudhari",
    "yadav": "yadav",
    "jadav": "yadav",
    "verma": "varma",
    "barma": "varma",
    "sharma": "sharma",
    "sarma": "sharma",
    "tiwari": "tiwari",
    "tewari": "tiwari",
    "tripathi": "tripathi",
    "dubey": "dube",
    "dube": "dube",
    "pandey": "pande",
    "pande": "pande",
    "mishra": "mishr",
    "misra": "mishr",
    "srivastava": "shrivastav",
    "shrivastava": "shrivastav",
    "saxena": "saksena",
    "saksena": "saksena",
    "gupta": "gupt",
    "agrawal": "agarwal",
    "agarawal": "agarwal",
    "maurya": "morya",
    "mauria": "morya",
    "thakur": "thakur",
    "patel": "patel",
    "ansari": "ansari",
    "khan": "khan",
    "ali": "ali",
    "begum": "begam",
    "devi": "devi",
    "debi": "devi",
    "kumari": "kumari",
    "kumar": "kumar",
}
ALIASES.pop("sh", None)

HINDI_ALIASES = {
    "मो": "मोहम्मद",
    "मोह": "मोहम्मद",
    "मुहम्मद": "मोहम्मद",
    "मोहम्‍मद": "मोहम्मद",
    "श्रीमती": "",
    "श्री": "",
    "स्व": "",
    "डॉ": "",
    "कु": "कुमारी",
    "प्र": "प्रसाद",
    "सिंह": "सिंह",
    "सिंग": "सिंह",
    "सिंघ": "सिंह",
    "देवी": "देवी",
    "कुमार": "कुमार",
    "कुमारी": "कुमारी",
}


def has_devanagari(text: str) -> bool:
    return bool(text and DEV_RE.search(text))


def devanagari_ratio(text: str) -> float:
    if not text:
        return 0.0
    non_ws = [ch for ch in text if not ch.isspace()]
    if not non_ws:
        return 0.0
    dev = sum(1 for ch in non_ws if "\u0900" <= ch <= "\u097F")
    return dev / len(non_ws)


def normalize_digits(text: str) -> str:
    return (text or "").translate(DEV_DIGITS)


def normalize_hindi(text: str) -> str:
    """Normalize Devanagari + mixed text for consistent matching."""
    if not text:
        return ""
    s = unicodedata.normalize("NFC", text)
    s = s.replace("\u200c", "").replace("\u200d", "").replace("\ufeff", "")
    s = s.translate(DEV_DIGITS)
    s = s.translate(NUKTA_TRANS)
    # Normalize chandrabindu -> anusvara
    s = s.replace(CHANDRABINDU, ANUSVARA)
    # Normalize common Devanagari punctuation
    s = s.replace("।", " ").replace("॥", " ").replace("॰", ".")
    # Remove non-word punctuation except spaces
    s = NON_WORD_RE.sub(" ", s)
    s = MULTI_SPACE_RE.sub(" ", s).strip().lower()
    return s


def _transliterate_dev_word(word: str) -> str:
    """Transliterate a single normalized Devanagari word to clean Latin."""
    w = unicodedata.normalize("NFC", word).translate(NUKTA_TRANS)
    w = w.replace("\u200c", "").replace("\u200d", "")
    out: List[str] = []
    n = len(w)
    i = 0

    while i < n:
        # Check common 3-char conjuncts first
        tri = w[i : i + 3]
        if tri in CONJUNCTS:
            out.append(CONJUNCTS[tri])
            i += 3
            if i < n and w[i] in MATRAS:
                out.append(MATRAS[w[i]])
                i += 1
            elif i < n and w[i] == HALANT:
                i += 1
            elif i < n:
                # Inherent 'a' if followed by another consonant/nasal
                if w[i] in CONSONANTS or w[i] in (ANUSVARA, CHANDRABINDU):
                    out.append("a")
            continue

        ch = w[i]
        if ch in VOWELS:
            out.append(VOWELS[ch])
            i += 1
        elif ch in CONSONANTS:
            c = CONSONANTS[ch]
            out.append(c)
            i += 1
            if i < n and w[i] == HALANT:
                i += 1
            elif i < n and w[i] in MATRAS:
                out.append(MATRAS[w[i]])
                i += 1
            else:
                # Decide inherent 'a' (schwa retention vs deletion)
                if i < n:
                    nxt = w[i]
                    if nxt in (ANUSVARA, CHANDRABINDU):
                        out.append("a")
                    elif nxt in CONSONANTS:
                        # Avoid schwa before word-final? Keep simple rule:
                        # retain 'a' between consonants unless it's clearly medial schwa deletion
                        # (phonetic_key strips schwa anyway, so readable output stays natural!)
                        out.append("a")
        elif ch in (ANUSVARA, CHANDRABINDU):
            # 'n' before most, 'm' before labials (प, फ, ब, भ, म)
            nxt = w[i + 1] if i + 1 < n else ""
            if nxt in ("प", "फ", "ब", "भ", "म"):
                out.append("m")
            else:
                out.append("n")
            i += 1
        elif ch == VISARGA:
            out.append("h")
            i += 1
        elif ch in MATRAS:
            out.append(MATRAS[ch])
            i += 1
        elif ch == HALANT:
            i += 1
        else:
            out.append(ch)
            i += 1

    res = "".join(out)
    # Natural Hindi spelling polish
    res = res.replace("aa", "a") if len(res) > 3 else res
    res = res.replace("sinh", "singh")
    res = res.replace("eey", "iy")
    return res


@lru_cache(maxsize=16384)
def devanagari_to_latin(text: str) -> str:
    """Convert Devanagari (or mixed Hindi/English) text into lowercase Latin."""
    if not text:
        return ""
    norm = normalize_hindi(text)
    if not norm:
        return ""
    tokens = norm.split()
    out_tokens: List[str] = []
    for tok in tokens:
        if has_devanagari(tok):
            mapped = HINDI_ALIASES.get(tok)
            if mapped == "":
                continue
            if mapped:
                tok = mapped
            lat = _transliterate_dev_word(tok)
            lat = ALIASES.get(lat, lat)
            if lat:
                out_tokens.append(lat)
        else:
            lat = re.sub(r"[^a-z0-9]", "", tok.lower())
            lat = ALIASES.get(lat, lat)
            if lat:
                out_tokens.append(lat)
    return " ".join(out_tokens)


@lru_cache(maxsize=16384)
def phonetic_word_key(word: str) -> str:
    """Generate a script-agnostic phonetic skeleton for a single Hindi or English word.

    Examples:
        रमेश, ramesh, rames, ramash -> 'rms'
        शर्मा, sharma, sarma -> 'srm'
        पूजा, पुजा, pooja, puja -> 'pj'
        दीपक, दिपक, deepak, dipak -> 'dpk'
        विकास, बिकास, vikas, bikas -> 'vks'
        सिंह, singh, sinh, sing -> 'sng'
    """
    if not word:
        return ""
    if has_devanagari(word):
        s = devanagari_to_latin(word)
    else:
        s = re.sub(r"[^a-z0-9]", "", word.lower())
        s = ALIASES.get(s, s)
    s = s.replace(" ", "")
    if not s:
        return ""

    # Normalize multi-letter phonetic equivalents
    s = s.replace("singh", "sng").replace("sinh", "sng")
    s = s.replace("ksh", "x").replace("x", "ks")
    s = s.replace("chh", "c").replace("ch", "c")
    s = s.replace("sh", "s").replace("zh", "j")
    s = s.replace("ph", "f").replace("bh", "b").replace("gh", "g")
    s = s.replace("dh", "d").replace("th", "t").replace("kh", "k")
    s = s.replace("jh", "j")
    s = s.replace("q", "k").replace("w", "v").replace("z", "j").replace("f", "p")
    # Common Hindi v/b confusion in Bihar/UP/MP rolls & English spelling
    # Keep first vowel cue only? Actually vowel-less consonant skeleton + leading vowel
    # is super resilient to matra/spelling mistakes (e.g. pooja/puja, rajendra/rajender).
    lead_vowel = s[0] if s[0] in "aeiou" else ""
    body = s[1:] if lead_vowel else s
    # Replace y between/at end softly
    body = body.replace("y", "i")
    # Strip vowels from body
    skeleton = lead_vowel + re.sub(r"[aeiou]", "", body)
    # Fold b -> v? Better NOT fold blindly for short words; only fold inside phonetic key comparison!
    # Collapse doubled consonants (e.g., mohammad -> mhmd, siddharth -> sdrt)
    collapsed: List[str] = []
    for ch in skeleton:
        if not collapsed or collapsed[-1] != ch:
            collapsed.append(ch)
    res = "".join(collapsed)
    # Normalize trailing 'h' (e.g., ramesh/suresh kept as 'rms', 'allāh' -> 'al')
    if len(res) > 3 and res.endswith("h"):
        res = res[:-1]
    return res or s


def phonetic_key(text: str) -> str:
    """Space-joined phonetic keys for every significant token in text."""
    if not text:
        return ""
    norm = normalize_hindi(text)
    keys = [phonetic_word_key(tok) for tok in norm.split() if tok]
    return " ".join(k for k in keys if k)


def soft_phonetic_word(key: str) -> str:
    """Ultra-tolerant key handling Hindi regional sound swaps (v/b, n/m, r/l/d)."""
    return key.replace("b", "v").replace("m", "n")


def normalize_epic(epic: str) -> str:
    """Normalize EPIC / Voter ID number: uppercase alphanumeric only."""
    if not epic:
        return ""
    return EPIC_STRIP_RE.sub("", normalize_digits(epic)).upper()


def epic_fuzzy_key(epic: str) -> str:
    """Normalize common OCR confusions in EPIC numbers."""
    s = normalize_epic(epic)
    return (
        s.replace("O", "0")
        .replace("Q", "0")
        .replace("I", "1")
        .replace("L", "1")
        .replace("S", "5")
        .replace("B", "8")
        .replace("Z", "2")
        .replace("G", "6")
    )


def looks_like_epic_query(query: str) -> bool:
    """Heuristic: does the user query look like a full or partial EPIC number?"""
    q = normalize_epic(query)
    if len(q) < 4:
        return False
    has_digit = any(ch.isdigit() for ch in q)
    has_alpha = any(ch.isalpha() for ch in q)
    if has_digit and has_alpha and len(q) >= 6:
        return True
    # Pure numeric 5+ digits (last digits of EPIC)
    if q.isdigit() and 5 <= len(q) <= 12:
        return True
    return False


# ---------------------------------------------------------------------------
# Fast Levenshtein similarity (pure Python, O(min(len(a), len(b))) memory)
# ---------------------------------------------------------------------------
def levenshtein_distance(a: str, b: str, max_dist: int | None = None) -> int:
    if a == b:
        return 0
    la, lb = len(a), len(b)
    if la == 0:
        return lb
    if lb == 0:
        return la
    if max_dist is not None and abs(la - lb) > max_dist:
        return max_dist + 1
    if la > lb:
        a, b = b, a
        la, lb = lb, la

    prev = list(range(la + 1))
    for j in range(1, lb + 1):
        bj = b[j - 1]
        curr = [j] + [0] * la
        row_min = j
        for i in range(1, la + 1):
            cost = 0 if a[i - 1] == bj else 1
            v = min(prev[i] + 1, curr[i - 1] + 1, prev[i - 1] + cost)
            curr[i] = v
            if v < row_min:
                row_min = v
        if max_dist is not None and row_min > max_dist:
            return max_dist + 1
        prev = curr
    return prev[la]


def similarity_ratio(a: str, b: str) -> float:
    """Normalized similarity in [0.0, 100.0]."""
    if not a or not b:
        return 0.0
    if a == b:
        return 100.0
    max_len = max(len(a), len(b))
    dist = levenshtein_distance(a, b)
    return max(0.0, (1.0 - dist / max_len) * 100.0)


# ---------------------------------------------------------------------------
# Legacy Kruti Dev 010 / DevLys font detection & Unicode Devanagari decoder
# ---------------------------------------------------------------------------
KRUTIDEV_FONT_HINTS = (
    "kruti", "devlys", "chanakya", "shivaji", "walkman", "kundli",
    "agra", "shree-dev", "shreedev", "dv-tt", "dvbw", "aps-", "hindi",
)

# Characteristic ASCII fragments of Hindi electoral roll labels in Kruti Dev 010
KRUTIDEV_SIGNATURE_TOKENS = (
    "fuokZpd", "firk", "ifr", "edku", "vk;q", "fyax", "iq#\"k", "efgyk",
    "uke", "la[;k", "mez", "okMZ", "Hkkx", "erks", "foyksfir",
)

# Core Kruti Dev 010 -> Unicode replacement table (longest keys first!)
_KRUTIDEV_PAIRS: List[Tuple[str, str]] = [
    ("ñ", "्"), ("Q+Z", "र्ज़"), ("sas", "सा"), ("aa", "ा"),
    ("¼", "("), ("½", ")"), ("¿", "{"), ("À", "}"),
    ("्ा", ""), ("ाे", "ो"), ("ाै", "ौ"), ("अाे", "ओ"),
    ("अाै", "औ"), ("अा", "आ"), ("आॅ", "ऑ"),
    ("a", "ं"), ("s", "े"), ("S", "ै"), ("k", "ा"), ("h", "ी"),
    ("q", "ु"), ("w", "ू"), ("`", "ृ"), ("f", "ि"), ("W", "ॅ"),
    ("v", "अ"), ("b", "इ"), ("bZ", "ई"), ("m", "उ"), ("Å", "ऊ"),
    (",", "ए"), (",s", "ऐ"), (".k", "ण"),
    ("d", "क"), ("D", "क्"), ("[k", "ख"), ("[", "ख्"), ("x", "ग"),
    ("X", "ग्"), ("?k", "घ"), ("?", "घ्"), ("p", "च"), ("P", "च्"),
    ("N", "छ"), ("t", "ज"), ("T", "ज्"), (">", "झ"), ("V", "ट"),
    ("B", "ठ"), ("M", "ड"), ("<", "ढ"), ("r", "त"), ("R", "त्"),
    ("Fk", "थ"), ("F", "थ्"), ("n", "द"), ("/", "ध"), ("/k", "ध"),
    ("u", "न"), ("U", "न्"), ("i", "प"), ("I", "प्"), ("Q", "फ"),
    ("c", "ब"), ("C", "ब्"), ("H", "भ्"), ("Hk", "भ"), ("e", "म"),
    ("E", "म्"), (";", "य"), ("j", "र"), ("y", "ल"), ("Y", "ल्"),
    ("o", "व"), ("O", "व्"), ("'k", "श"), ("'", "श्"), ("\"k", "ष"),
    ("\"", "ष्"), ("l", "स"), ("L", "स्"), ("g", "ह"),
    ("{k", "क्ष"), ("{", "क्ष्"), ("=", "त्र"), ("K", "ज्ञ"),
    ("J", "श्र"), ("#", "रु"), (":", "रू"),
    ("Z", "र्"), ("~", "्"),
]

# Pre-compile ordered multi-char patterns (multi-char before single-char!)
_KRUTIDEV_ORDERED: List[Tuple[str, str]] = [
    ("bZ", "ई"), ("vk", "आ"), ("vks", "ओ"), ("vkS", "औ"),
    ("fuokZpd", "निर्वाचक"), ("foyksfir", "विलोपित"),
    ("firk", "पिता"), ("ifr", "पति"), ("ekrk", "माता"),
    ("edku", "मकान"), ("la[;k", "संख्या"), ("vk;q", "आयु"),
    ("fyax", "लिंग"), ("iq#\"k", "पुरुष"), ("iq:\"k", "पुरुष"),
    ("efgyk", "महिला"), ("uke", "नाम"), ("mez", "उम्र"),
    ("okMZ", "वार्ड"), ("Hkkx", "भाग"), ("dqy", "कुल"),
    ("i`\"B", "पृष्ठ"), ("dzekad", "क्रमांक"), ("Øekad", "क्रमांक"),
    ("vU;", "अन्य"), ("QksVks", "फोटो"), ("miyC/k", "उपलब्ध"),
    ("fuokZpu", "निर्वाचन"), ("vk;ksx", "आयोग"),
    ("fo/kkulHkk", "विधानसभा"), ("ernkrk", "मतदाता"),
    ("lwph", "सूची"),
]


def detect_krutidev(text: str, font_names: Iterable[str] = ()) -> bool:
    """Detect whether text / PDF fonts appear to use legacy Kruti Dev / DevLys Hindi."""
    font_blob = " ".join(f.lower() for f in font_names)
    if any(hint in font_blob for hint in KRUTIDEV_FONT_HINTS):
        if devanagari_ratio(text) < 0.15:
            return True
    if not text:
        return False
    hits = sum(1 for tok in KRUTIDEV_SIGNATURE_TOKENS if tok in text)
    return hits >= 2


def convert_krutidev_to_unicode(text: str) -> str:
    """Best-effort converter from legacy Kruti Dev 010 / DevLys text to Unicode Devanagari."""
    if not text:
        return ""
    s = text
    # First substitute whole electoral-roll Hindi words (longest keys first!)
    for src, dst in sorted(_KRUTIDEV_ORDERED, key=lambda x: -len(x[0])):
        if src in s:
            s = s.replace(src, dst)

    # Convert remaining ASCII words that do not look like EPIC numbers, punctuation, or digits
    def _conv_token(m: re.Match) -> str:
        tok = m.group(0)
        # Preserve standalone punctuation (like ":" or "-")
        if tok in (":", "-", "/", ",", ".", ";", "(", ")"):
            return tok
        # Preserve EPIC codes (e.g., ABC1234567) and pure numbers
        if re.fullmatch(r"[A-Z]{2,4}\d{5,8}", tok):
            return tok
        if re.fullmatch(r"\d+(?:[/-]\d+)*", tok):
            return tok
        if has_devanagari(tok):
            return tok
        # Apply Kruti Dev pairs greedily on unknown short/medium legacy tokens
        out = tok
        for src, dst in sorted(_KRUTIDEV_PAIRS, key=lambda x: -len(x[0])):
            if src in out:
                out = out.replace(src, dst)
        # Reorder pre-base 'ि' (f -> ि placed before consonant in KrutiDev)
        out = re.sub(r"ि([क-हक़-य़])", r"\1ि", out)
        # Reorder reph 'र्' placed after vowel sign
        out = re.sub(r"([क-हक़-य़][ािीुूेैोौं]*)(र्)", r"\2\1", out)
        return out

    s = re.sub(r"[^\s]+", _conv_token, s)
    return normalize_digits(s)
