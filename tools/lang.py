from __future__ import annotations

"""Language detection + script preference for KIAN.

Three things:
1. detect_language(text)            -> 'te' or 'en' based on content
2. detect_language_directive(text)  -> explicit meta-requests like "talk in telugu",
                                       "use english letters" — these override content detection
3. TELUGU_TRANSLIT_WORDS            -> wide vocab of common transliterated Telugu tokens
"""

import re

TELUGU_SCRIPT_RE = re.compile(r"[ఀ-౿]")

# Common transliterated Telugu tokens. Aiming for recall now — the orchestrator
# adds extra stickiness so false positives are recoverable across turns.
TELUGU_TRANSLIT_WORDS = {
    # pronouns + variants
    "nenu", "naku", "nakku", "naaku", "nakey",
    "nuvvu", "neeku", "nikku", "nikkey", "nuvu",
    "memu", "manam", "manaki", "manaku",
    "atadu", "ame", "vaadu", "vaaru", "vallu", "vaariki", "vaariko",
    "meeru", "meeku", "meekem",
    # question words
    "enti", "emi", "emiti", "emitra", "emiraa",
    "evaru", "ekkada", "eppudu", "eppatiki", "endhuku", "enduku",
    "ela", "elaa", "elaga", "edi",
    # high-frequency verbs / verb endings
    "unav", "untava", "untunnav", "untunnaru", "vunnav", "vunnaru", "vunna",
    "chestunnav", "chestunnaru", "chesthunna", "chestunna", "chestun",
    "chastunav", "chastunnav", "chayagalavu", "chayagalava", "chayadam",
    "cheppu", "cheppandi", "cheppara", "cheppaali", "chepta", "cheppali",
    "cheyandi", "chesta", "chesthunna", "cheyali", "chesi",
    "vachindi", "vachindhi", "vellu", "vellam", "vellipoyaru", "vellanu",
    "ravadam", "ravale", "raa", "raadu", "raavu",
    "padu", "padava", "padaa", "padaali", "padatav", "padathav",
    # nouns common in chat
    "panulu", "pani", "panichesta", "panichestunnav", "pata", "pataalu",
    # modifiers / fillers
    "konchem", "konnchem", "konni", "kontha",
    "ledu", "ledhu", "vundi", "vunna", "vundani",
    "kosam", "varaku", "lopu", "bayata", "kanna", "kuda", "koda",
    # conjunctions / postpositions
    "loni", "loku", "lopaliki", "valla", "kotha", "kothaga", "tho", "thoki",
    # greetings
    "namaskaram", "namaste", "bagunnara", "bagunna", "bagunnaru", "baagunnara",
    "manchidi", "andariki", "anduku",
    # very common chatty fillers
    "sare", "saare", "sarinatiki", "ayyo", "ayyoo", "abbo",
    # language reference
    "telugu", "telugulo",
    # short tokens that are strong only in combination — they need at least
    # one other Telugu word in the message to count (filtered downstream).
    "nv", "mr",
}

# Tokens too weak alone to flag — they fire only if other Telugu words appear.
_WEAK_TOKENS = {"nv", "mr", "padu", "ra", "raa"}


def detect_language(text: str) -> str:
    """Return 'te' for Telugu, 'en' otherwise.

    Telugu script → always 'te'.
    Transliterated → 'te' if strong markers present, or ratio ≥ 15%.
    """
    if not text:
        return "en"
    if TELUGU_SCRIPT_RE.search(text):
        return "te"
    words = re.findall(r"[a-zA-Z]+", text.lower())
    if not words:
        return "en"
    strong = sum(1 for w in words if w in TELUGU_TRANSLIT_WORDS and w not in _WEAK_TOKENS)
    weak = sum(1 for w in words if w in _WEAK_TOKENS)
    hits = strong + (weak if strong > 0 else 0)  # weak tokens only count if a strong one exists
    if hits >= 1 and hits / len(words) >= 0.15:
        return "te"
    return "en"


# ── Explicit user directives ────────────────────────────────────────────────

_DIRECTIVE_TE = re.compile(
    r"(?:talk|speak|respond|reply|chat|write|answer|say)\s+"
    r"(?:to\s+me\s+|with\s+me\s+|back\s+)?(?:in\s+|using\s+)?telugu\b",
    re.IGNORECASE,
)
_DIRECTIVE_EN = re.compile(
    r"(?:talk|speak|respond|reply|chat|write|answer|say|switch)\s+"
    r"(?:to\s+me\s+|with\s+me\s+|back\s+)?(?:in\s+|to\s+|using\s+)?english\b",
    re.IGNORECASE,
)
_DIRECTIVE_ROMAN = re.compile(
    r"\b(english\s+letters?|english\s+alphabets?|english\s+characters?|"
    r"roman(?:ized|ised)?(?:\s+script|\s+letters)?|"
    r"english\s+script|telugu\s+in\s+english|engletters?|eng\s+letters?|"
    r"transliterat(?:ed|ion))\b",
    re.IGNORECASE,
)
_DIRECTIVE_NATIVE = re.compile(
    r"\b(telugu\s+script|telugu\s+letters?|telugu\s+lipi|telugu\s+alphabets?|"
    r"native\s+script|telugu\s+characters?|native\s+letters?)\b",
    re.IGNORECASE,
)


def detect_language_directive(text: str) -> dict:
    """Detect explicit meta-requests about output language/script.

    Returns {"lang": "te"|"en"|None, "script": "roman"|"native"|None}.
    None values mean 'no preference change in this turn'."""
    out: dict = {"lang": None, "script": None}
    if _DIRECTIVE_TE.search(text):
        out["lang"] = "te"
    elif _DIRECTIVE_EN.search(text):
        out["lang"] = "en"
    if _DIRECTIVE_ROMAN.search(text):
        out["script"] = "roman"
    elif _DIRECTIVE_NATIVE.search(text):
        out["script"] = "native"
    return out
