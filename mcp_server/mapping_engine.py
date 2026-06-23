"""
Mapping-Engine für den Semantik MCP Server.

Enthält alle Textanalyse- und Normalisierungsfunktionen, alle
globalen Mapping-Datenstrukturen und Callbacks, unabhängig vom
MCP-Protokoll.
"""

import json
import logging
import re
import threading
from collections import Counter
from typing import Any, cast

from mcp_server.config import ROOT_DIR

logger = logging.getLogger(__name__)

# Cache für normalisierte Texte zur Reduzierung der CPU-Last
_NORM_CACHE: dict[str, str] = {}
_MAX_CACHE_SIZE: int = 1000


# ---------------------------------------------------------------------------
#  Daten laden (mit Fehlerbehandlung)
# ---------------------------------------------------------------------------

# Mappings: kanonischer Name → Liste von Varianten
MAPPINGS: dict[str, list[str]] = {}
PROTECTED: list[str] = []
PROTECTED_PHRASES: list[str] = []

# Laden von mappings.json und protected_terms.json
try:
    with open(ROOT_DIR / "mappings.json", encoding="utf-8") as _f:
        _loaded: Any = json.load(_f)
    if isinstance(_loaded, dict):
        # Nur gültige Mappings (kanonisch → list[str]) übernehmen
        for _k, _v in cast(dict[Any, Any], _loaded).items():
            if isinstance(_v, list):
                MAPPINGS[str(_k)] = [str(x) for x in cast(list[Any], _v)]
except (FileNotFoundError, json.JSONDecodeError, PermissionError) as exc:
    logger.error("mappings.json konnte nicht geladen werden: %s", exc)

try:
    with open(ROOT_DIR / "protected_terms.json", encoding="utf-8") as _f:
        _raw: Any = json.load(_f)
    if isinstance(_raw, dict):
        PROTECTED = [str(t) for t in cast(list[Any], _raw.get("terms", []))]  # type: ignore[misc]
        PROTECTED_PHRASES = [str(p) for p in cast(list[Any], _raw.get("phrases", []))]  # type: ignore[misc]
    elif isinstance(_raw, list):
        PROTECTED = [str(t) for t in _raw]  # type: ignore[misc]
except (FileNotFoundError, json.JSONDecodeError, PermissionError) as exc:
    logger.error("protected_terms.json konnte nicht geladen werden: %s", exc)

# ---------------------------------------------------------------------------
#  Hilfsfunktionen
# ---------------------------------------------------------------------------


def _build_reverse(mapping: dict[str, list[str]]) -> dict[str, str]:
    """Baut Reverse-Mapping: Variante (lower) → Kanonischer Name."""
    rev: dict[str, str] = {}
    for canonical, variants in mapping.items():
        for v in variants:
            rev[str(v).lower()] = str(canonical)
    return rev


# Reverse-Mapping: Variante (lower) → kanonischer Name
REVERSE: dict[str, str] = _build_reverse(MAPPINGS)

PROTECTED_LOWER: list[str] = [t.lower() for t in PROTECTED]

# Thread-Safety: RLock für alle globalen Mappings-Datenstrukturen
_MAPPING_LOCK: threading.RLock = threading.RLock()


def _compile_protected_regex(terms: list[str]) -> "re.Pattern[str]":
    """
    Kompiliert den Schutz-Regex sicher.
    Verhindert ReDoS durch Begrenzung der Pattern-Länge und Nutzung von re.escape.
    """
    if not terms:
        return re.compile(r"($^)", re.IGNORECASE)

    limit = 200
    selected_terms = terms[:limit]

    pattern = r"\b(" + "|".join(re.escape(t) for t in selected_terms) + r")\b"
    return re.compile(pattern, re.IGNORECASE)


PROTECTED_RE = _compile_protected_regex(PROTECTED)

SAFE_REPLACEMENTS: dict[str, str] = {"k": "C", "°c": "°C", "°f": "°F"}


def _normalize_term(term: str) -> str:
    t = term.strip()
    low = t.lower()
    if low in SAFE_REPLACEMENTS:
        return SAFE_REPLACEMENTS[low]
    with _MAPPING_LOCK:
        if low in PROTECTED_LOWER:
            return PROTECTED[PROTECTED_LOWER.index(low)]
        if low in REVERSE:
            canonical = REVERSE[low]
            # Nur anwenden wenn ≥ 4 Zeichen Ersparnis
            # (sonst lohnt sich der Overhead nicht)
            if len(term) - len(canonical) >= 4:
                return canonical
    return t


# ---------------------------------------------------------------------------
#  Entity-Patterns (Regex-Caching)
# ---------------------------------------------------------------------------

_entity_patterns: dict[str, re.Pattern[str]] = {}


def _rebuild_entity_patterns() -> None:
    """Baut kompilierte Entity-Patterns aus MAPPINGS neu auf."""
    global _entity_patterns
    _entity_patterns = {
        term: re.compile(rf"\b{re.escape(v)}\b", re.IGNORECASE)
        for term, variants in MAPPINGS.items()
        for v in variants
    }


_rebuild_entity_patterns()


def refresh_global_mappings() -> None:
    """
    Callback: Wird aufgerufen wenn der Tracker neue Mappings per Auto-Approve
    erstellt hat. Baut globale Datenstrukturen neu auf.
    Thread-safe: Schließt den MAPPING_LOCK, um Race Conditions zu verhindern.
    """
    global REVERSE, PROTECTED_LOWER, PROTECTED_RE, _entity_patterns  # noqa: PLW0603
    new_reverse = _build_reverse(MAPPINGS)
    new_protected_lower = [t.lower() for t in PROTECTED]
    new_protected_re = _compile_protected_regex(PROTECTED)
    new_entity_patterns = {
        term: re.compile(rf"\b{re.escape(v)}\b", re.IGNORECASE)
        for term, variants in MAPPINGS.items()
        for v in variants
    }
    with _MAPPING_LOCK:
        REVERSE = new_reverse  # type: ignore[misc]
        PROTECTED_LOWER = new_protected_lower  # type: ignore[misc]
        PROTECTED_RE = new_protected_re  # type: ignore[misc]
        _entity_patterns = new_entity_patterns
        _NORM_CACHE.clear()
    logger.info("Globale Mappings nach Auto-Approve neu aufgebaut.")


# ---------------------------------------------------------------------------
#  Sprachprofile für detect_language
# ---------------------------------------------------------------------------

def _load_language_profiles() -> dict[str, dict[str, Any]]:
    """Lädt Sprachprofile aus languages.json."""
    lang_path = ROOT_DIR / "mcp_server" / "languages.json"
    try:
        with open(lang_path, "r", encoding="utf-8") as fh:
            profiles = cast(dict[str, dict[str, Any]], json.load(fh))
            # Konvertiere Listen in Sets für schnelleren Lookup
            for lang in profiles:
                profiles[lang]["stopwords"] = set(profiles[lang]["stopwords"])
                profiles[lang]["chars"] = set(profiles[lang]["chars"])
            return profiles
    except (OSError, json.JSONDecodeError) as exc:
        logger.error("Sprachprofile konnten nicht geladen werden: %s", exc)
        return {}


_LANGUAGE_PROFILES = _load_language_profiles()



def _detect_script(text: str) -> str | None:
    """Erkennt Nicht-Lateinische Schriftarten anhand von Unicode-Blöcken."""
    counts: Counter[str] = Counter()
    for ch in text:
        cp = ord(ch)
        if 0x0400 <= cp <= 0x052F:
            counts["ru"] += 1
        elif 0x0600 <= cp <= 0x06FF or 0x0750 <= cp <= 0x077F or 0x08A0 <= cp <= 0x08FF:
            counts["ar"] += 1
        elif 0x0590 <= cp <= 0x05FF or 0xFB1D <= cp <= 0xFB4F:
            counts["he"] += 1
        elif 0x0370 <= cp <= 0x03FF or 0x1F00 <= cp <= 0x1FFF:
            counts["el"] += 1
        elif 0x3040 <= cp <= 0x30FF:
            counts["ja"] += 1
        elif 0x4E00 <= cp <= 0x9FFF or 0x3400 <= cp <= 0x4DBF or 0xF900 <= cp <= 0xFAFF:
            counts["zh"] += 1
        elif 0xAC00 <= cp <= 0xD7AF:
            counts["ko"] += 1
    if not counts:
        return None
    best_tuple = counts.most_common(1)[0]
    best = best_tuple[0]
    count = best_tuple[1]
    if count >= max(2, len(text) * 0.15):
        return best
    return None


def detect_language(text: str) -> str:
    if not text or not text.strip():
        return "unknown"

    text = text.strip()

    # 1. Nicht-Lateinische Skripte sofort zuordnen
    script_hit = _detect_script(text)
    if script_hit:
        return script_hit

    text_lower = text.lower()
    words = re.findall(r"\w+", text_lower)
    total_words = len(words)
    if total_words == 0:
        return "unknown"

    scores: dict[str, float] = {}
    for lang, profile in _LANGUAGE_PROFILES.items():
        stop_set = profile["stopwords"]
        stop_matches = sum(1 for w in words if w in stop_set)
        score = stop_matches / total_words

        char_bonus = 0.0
        char_set = profile.get("chars", set())
        if char_set:
            text_len = len(text_lower)
            char_hits = sum(text_lower.count(ch) for ch in char_set)
            if text_len:
                char_bonus = (char_hits / text_len) * 1.5
        scores[lang] = score + char_bonus

    sorted_scores = sorted(scores.items(), key=lambda x: x[1], reverse=True)
    best_lang, best_score = sorted_scores[0]
    second_score = sorted_scores[1][1] if len(sorted_scores) > 1 else 0.0

    if best_score == 0:
        return "unknown"

    if total_words < 5:
        if best_score < 0.01:
            return "unknown"
        return best_lang

    if second_score > 0 and second_score >= best_score * 0.65:
        return "mixed"

    return best_lang


# ---------------------------------------------------------------------------
#  Text-Operationen (pure Functions)
# ---------------------------------------------------------------------------


def map_text(text: str) -> str:
    if not text:
        return ""
    
    if text in _NORM_CACHE:
        return _NORM_CACHE[text]

    with _MAPPING_LOCK:
        phrases_snapshot = list(PROTECTED_PHRASES)
    placeholders: dict[str, str] = {}
    shielded = text
    for phrase in phrases_snapshot:
        if not phrase:
            continue
        pattern = re.compile(re.escape(phrase), re.IGNORECASE)
        def _ph_repl(m: re.Match[str]) -> str:
            placeholder = f"\x00PH{len(placeholders)}\x00"
            placeholders[placeholder] = m.group(0)
            return placeholder
        shielded = pattern.sub(_ph_repl, shielded)

    words = shielded.split()
    normalized = [_normalize_term(w) for w in words]
    result = " ".join(normalized)

    for placeholder, original in placeholders.items():
        result = result.replace(placeholder, original)
    
    # Cache-Management: Einfaches Pruning bei Überlauf
    if len(_NORM_CACHE) >= _MAX_CACHE_SIZE:
        _NORM_CACHE.clear()
    _NORM_CACHE[text] = result

    return result


def summarize_text(text: str, max_sentences: int = 3) -> str:
    sentences: list[str] = [
        s.strip() for s in re.split(r"[.!?]+(?:\s+|$)", text.strip()) if s.strip()
    ]
    if not sentences:
        return ""
    if len(sentences) <= max_sentences:
        return ". ".join(sentences) + "."
    with _MAPPING_LOCK:
        reverse_snapshot = dict(REVERSE)
    scored: list[tuple[float, str]] = []
    for i, s in enumerate(sentences):
        score: float = sum(1 for w in s.split() if w.lower() in reverse_snapshot) + 0.0
        score += 1.0 / (i + 1)
        scored.append((score, s))
    scored.sort(key=lambda x: x[0], reverse=True)
    top: list[str] = [s for _, s in scored[:max_sentences]]
    return ". ".join(top) + "."


def compare_versions(text1: str, text2: str) -> dict[str, Any]:
    words1 = text1.split()
    words2 = text2.split()
    norm1: list[str] = [_normalize_term(w) for w in words1]
    norm2: list[str] = [_normalize_term(w) for w in words2]
    set1 = set(norm1)
    set2 = set(norm2)
    added: list[str] = list(set2 - set1)
    removed: list[str] = list(set1 - set2)
    unchanged: int = len(set1 & set2)
    return {
        "original_length": len(words1),
        "optimized_length": len(words2),
        "unchanged_words": unchanged,
        "added_words": added,
        "removed_words": removed,
        "text1_normalized": " ".join(norm1),
        "text2_normalized": " ".join(norm2),
    }


def extract_entities(text: str) -> list[str]:
    with _MAPPING_LOCK:
        patterns_snapshot = dict(_entity_patterns)
    entities: set[str] = set()
    for term, pattern in patterns_snapshot.items():
        if pattern.search(text):
            entities.add(term)
    return sorted(entities)
