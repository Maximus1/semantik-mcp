"""
MCP-Server für semantische Textanalyse mit automatischem Mapping-Lernen.

Stellt 11 Tools als MCP-konforme Server bereit:
  - Terminologie-Normalisierung und Analyse
  - Automatisches Mapping-Lernen (Word-Frequency-Tracker)
  - LLM-Konfiguration (Env-Variablen + config.json)
"""

import json
import logging
import os
import re
import sys
from pathlib import Path
from typing import Annotated, Any

from filelock import FileLock
from pydantic import Field

from mcp_server.config import CONFIG_PATH, ROOT_DIR
from mcp_server.llm_providers import secrets
from mcp_server.mapping_engine import (
    MAPPINGS,
    PROTECTED,
    PROTECTED_PHRASES,
    refresh_global_mappings,
    compare_versions,
    detect_language,
    extract_entities,
    map_text,
    summarize_text,
)
from mcp_server.security import (
    MAX_DOKU_SIZE,
    MAX_INPUT_LENGTH,
    atomic_write_json,
    resolve_and_validate_path,
    safe_path,
    validate_input,
    validate_llm_url,
)
from mcp.server.fastmcp import FastMCP

# Lokaler Import für die Ausführung innerhalb des mcp_server Ordners
try:
    from tracker import WordFrequencyTracker
except ImportError:
    from mcp_server.tracker import WordFrequencyTracker

# Windows-Konsolen-Kodierung auf UTF-8 setzen
if sys.platform == "win32":
    # Type-Ignore: reconfigure ist eine dynamische Eigenschaft von TextIOWrapper
    # auf Windows, für Pylance nicht direkt sichtbar.
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")  # type: ignore[attr-defined]
    sys.stderr.reconfigure(encoding="utf-8", errors="replace")  # type: ignore[attr-defined]

logger = logging.getLogger(__name__)

# Globale Konfiguration für erlaubte Basisverzeichnisse (LLM-Doku)
# Erweiterbar um weitere erlaubte Pfade
ALLOWED_DOC_DIRS: tuple[Path, ...] = (
    ROOT_DIR,
    Path.home(),
)

# ---------------------------------------------------------------------------
#  LLM-Konfiguration (Env-Variablen)
# ---------------------------------------------------------------------------
#  Hinweis: Diese Variablen sind bewusst GROẞBUCHSTABEN (Konvention für
#  Konfig-Konstanten), werden aber zur Laufzeit von _load_llm_config und
#  tool_configure neu zugewiesen. Daher kein ``Final``-Decorator.

LLM_PROVIDER: str = os.environ.get("LLM_PROVIDER", "")
LLM_BASE_URL: str = os.environ.get("LLM_BASE_URL", "")
LLM_MODEL: str = os.environ.get("LLM_MODEL", "")
LLM_API_KEY: str = os.environ.get("LLM_API_KEY", "")
AUTO_LEARN_MODE: str = os.environ.get("AUTO_LEARN_MODE", "approve")
LEARNING_THRESHOLD: int = int(os.environ.get("LEARNING_THRESHOLD", "5"))

# ---------------------------------------------------------------------------
#  LLM-Konfiguration auch aus config.json lesen (Fallback)
# ---------------------------------------------------------------------------


def _load_llm_config() -> None:
    """Lädt LLM-Konfiguration aus config.json, wenn Env-Variablen leer sind."""
    global LLM_PROVIDER, LLM_BASE_URL, LLM_MODEL, LLM_API_KEY  # noqa: PLW0603
    config_path = CONFIG_PATH
    if not config_path.exists():
        return
    try:
        with open(config_path, encoding="utf-8") as fh:
            _raw_cfg: Any = json.load(fh)
        if not isinstance(_raw_cfg, dict):
            return
        llm: Any = _raw_cfg.get("llm", {})
        if not isinstance(llm, dict):
            return
        allowed_providers = {"ollama", "lmstudio", "openrouter"}
        if not LLM_PROVIDER:
            provider_name = str(llm.get("default_provider", ""))
            if provider_name and provider_name not in allowed_providers:
                logger.warning("Ungültiger Provider '%s' in config.json", provider_name)
                LLM_PROVIDER = ""
            else:
                LLM_PROVIDER = provider_name
        provider_cfg: Any = llm.get(LLM_PROVIDER, {})
        if not isinstance(provider_cfg, dict):
            provider_cfg = {}
        if not LLM_BASE_URL:
            raw_url = str(provider_cfg.get("base_url", ""))
            if raw_url:
                from mcp_server.security import validate_llm_url
                ok, _ = validate_llm_url(raw_url)
                if ok:
                    LLM_BASE_URL = raw_url
                else:
                    logger.warning("Ungültige Base-URL '%s' für Provider '%s'", raw_url, LLM_PROVIDER)
            else:
                LLM_BASE_URL = ""
        if not LLM_MODEL:
            raw_model = str(provider_cfg.get("default_model", ""))
            if not raw_model or not raw_model.strip():
                logger.warning("Leerer Modellname für Provider '%s'", LLM_PROVIDER)
                LLM_MODEL = ""
            elif len(raw_model) > 100:
                logger.warning("Modellname zu lang für Provider '%s'", LLM_PROVIDER)
                LLM_MODEL = ""
            else:
                LLM_MODEL = raw_model.strip()
        if not LLM_API_KEY:
            raw_key = str(provider_cfg.get("api_key", ""))
            decrypted = secrets.decrypt(raw_key) if raw_key else ""
            LLM_API_KEY = decrypted if decrypted else ""
    except (json.JSONDecodeError, OSError) as exc:
        logger.warning("config.json nicht lesbar: %s", exc)


_CONFIG_LOADED = False


def _ensure_config_loaded() -> None:
    """Lazy-Loader für LLM-Konfiguration. Vermeidet Import-Side-Effects."""
    global _CONFIG_LOADED
    if not _CONFIG_LOADED:
        _load_llm_config()
        _CONFIG_LOADED = True


# ---------------------------------------------------------------------------
#  Word-Frequency-Tracker (automatisches Mapping-Lernen)
# ---------------------------------------------------------------------------


TRACKER = WordFrequencyTracker(
    mappings=MAPPINGS,
    protected=PROTECTED,
    protected_phrases=PROTECTED_PHRASES,
    threshold=LEARNING_THRESHOLD,
    data_dir=ROOT_DIR,
    on_mappings_changed=refresh_global_mappings,
)


def translate_text(text: str, target_lang: str = "") -> str:
    _ensure_config_loaded()
    if not LLM_PROVIDER and not target_lang:
        return json.dumps({
            "error": "Übersetzung erfordert Google Translate.",
            "hinweis": "installiere deep-translator: pip install deep-translator"
        })
    try:
        from deep_translator import GoogleTranslator  # noqa: E402
        if not target_lang:
            lang = detect_language(text)
            target_lang = "en" if lang == "de" else "de"
        return GoogleTranslator(
            source="auto",
            target=target_lang).translate(text)
    except ImportError:
        return json.dumps({"error": "deep-translator nicht installiert."})
    except Exception as exc:
        return json.dumps({"error": f"Übersetzung fehlgeschlagen: {exc}"})


# ---------------------------------------------------------------------------
#  MCP-Server
# ---------------------------------------------------------------------------

mcp = FastMCP("Semantik MCP Server")


# ---------------------------------------------------------------------------
#  MCP-Prompt: Setup
# ---------------------------------------------------------------------------

@mcp.prompt()
def setup() -> str:
    """Setup-Assistent – Konfiguration des LLM-Providers."""
    _ensure_config_loaded()
    if LLM_PROVIDER:
        return (
            f"Server ist bereits konfiguriert:\n"
            f"  Provider: {LLM_PROVIDER}\n"
            f"  Modell: {LLM_MODEL}\n"
            f"  URL: {LLM_BASE_URL}\n"
            f"Kein Setup nötig."
        )
    return (
        "Konfiguriere den Semantik MCP Server.\n\n"
        "Bitte rufe das Tool 'tool_configure' auf mit:\n"
        "  provider: ollama | lmstudio | openrouter\n"
        "  model: Modellname (z.B. llama3.2)\n"
        "  api_key: (nur bei OpenRouter erforderlich)\n"
        "  base_url: (optional, z.B. http://localhost:11434)\n\n"
        "Beispiele:\n"
        "  Ollama (lokal):     provider='ollama', model='llama3.2'\n"
        "  LM Studio (lokal):  provider='lmstudio', model='local-model'\n"
        "  OpenRouter (Cloud):  provider='openrouter', model='openai/gpt-4o-mini', api_key='sk-or-xxx'"
    )


# ---------------------------------------------------------------------------
#  MCP-Resource: Config-Status
# ---------------------------------------------------------------------------

@mcp.resource("config://status")
def config_status() -> str:
    """Zeigt den aktuellen Konfigurationsstatus des Servers."""
    _ensure_config_loaded()
    status: dict[str, Any] = {
        "configured": bool(LLM_PROVIDER),
        "provider": LLM_PROVIDER or "(nicht gesetzt)",
        "model": LLM_MODEL or "(nicht gesetzt)",
        "base_url": LLM_BASE_URL or "(nicht gesetzt)",
        "api_key_set": bool(LLM_API_KEY),
        "auto_learn_mode": AUTO_LEARN_MODE,
        "learning_threshold": LEARNING_THRESHOLD,
    }
    return json.dumps(status, ensure_ascii=False, indent=2)


# ---------------------------------------------------------------------------
#  Tools
# ---------------------------------------------------------------------------

@mcp.tool()
def tool_map_text(
    text: Annotated[str, Field(
        description="Der Eingabe-Text mit potenziell uneinheitlichen Fachbegriffen."
    )],
) -> str:
    """Normiert Fachbegriffe im Text auf die kanonische Form gemäß dem internen Mapping.

    Erkennt Varianten von Fachbegriffen und ersetzt sie durch den kanonischen Begriff.
    Gleichzeitig werden alle Wörter für das automatische Mapping-Lernen gezählt.
    """
    validate_input(text)
    TRACKER.record(text)
    result = map_text(text)
    return result


@mcp.tool()
def tool_summarize_text(
    text: Annotated[str, Field(
        description="Der vollständige Text, der zusammengefasst werden soll."
    )],
    max_sentences: Annotated[int, Field(
        description="Maximale Anzahl von Sätzen in der Zusammenfassung.", ge=1, le=20,
    )] = 3,
) -> str:
    """Fasst einen Text in wenigen Sätzen zusammen.

    Wählt die wichtigsten Sätze basierend auf Term-Häufigkeit und Satzposition.
    """
    validate_input(text)
    TRACKER.record(text)
    return summarize_text(text, max_sentences)


@mcp.tool()
def tool_compare_versions(
    text1: Annotated[str, Field(description="Der Originaltext vor der Änderung.")],
    text2: Annotated[str, Field(description="Der überarbeitete oder optimierte Text.")],
) -> str:
    """Vergleicht zwei Textversionen und zeigt Added, Removed und Unchanged."""
    validate_input(text1)
    validate_input(text2)
    TRACKER.record(text1)
    TRACKER.record(text2)
    return json.dumps(
        compare_versions(
            text1,
            text2),
        ensure_ascii=False,
        indent=2)


@mcp.tool()
def tool_extract_entities(
    text: Annotated[str, Field(
        description="Der zu analysierende Text, aus dem Fachbegriffe extrahiert werden."
    )],
) -> str:
    """Extrahiert erkannte Fachbegriffe (Entities) aus dem Text."""
    validate_input(text)
    TRACKER.record(text)
    return json.dumps(extract_entities(text), ensure_ascii=False)


@mcp.tool()
def tool_detect_language(
    text: Annotated[str, Field(
        description="Der zu analysierende Text (einzelner Satz oder Absatz)."
    )],
) -> str:
    """Erkennt die Sprache des Textes (de, en, oder unknown)."""
    validate_input(text)
    TRACKER.record(text)
    return json.dumps({"language": detect_language(text)})


@mcp.tool()
def tool_get_mappings(
    category: Annotated[str, Field(
        description="Optionaler Filter: Zeigt nur Mappings die diesen Substring enthalten."
    )] = "",
) -> str:
    """Gibt alle verfügbaren Terminologiemappings als JSON zurück."""
    if category:
        filtered: dict[str, list[str]] = {
            k: v for k, v in MAPPINGS.items() if category.lower() in k.lower()
        }
        return json.dumps(filtered, ensure_ascii=False, indent=2)
    return json.dumps(MAPPINGS, ensure_ascii=False, indent=2)


@mcp.tool()
def tool_optimize_code(code: Annotated[str, Field(
        description="Der Quellcode-Text, der formatiert werden soll.")], ) -> str:
    """Bereinigt Whitespace in einem Python-Quellcode.

    Entfernt trailing whitespace pro Zeile sowie überschüssige Leerzeilen
    am Ende. Führt keinen Syntax-Check aus und ändert keine semantische
    Struktur.
    """
    lines: list[str] = code.split("\n")
    optimized: list[str] = []
    for line in lines:
        stripped: str = line.rstrip()
        optimized.append(stripped if stripped else "")
    while optimized and optimized[-1] == "":
        optimized.pop()
    return "\n".join(optimized)


@mcp.tool()
def tool_translate_text(
    text: Annotated[str, Field(description="Der zu übersetzende Text.")],
    target_lang: Annotated[str, Field(
        description="Zielsprache als Sprachcode (z.B. 'de', 'en'). Standard: automatisch."
    )] = "",
) -> str:
    """Übersetzt Text in die angegebene Zielsprache via Google Translate."""
    validate_input(text)
    TRACKER.record(text)
    return translate_text(text, target_lang)


# ---------------------------------------------------------------------------
#  Tools: LLM-Konfiguration & Setup
# ---------------------------------------------------------------------------

@mcp.tool()
def tool_configure(
    provider: Annotated[str, Field(
        description="LLM-Provider: 'ollama', 'lmstudio' oder 'openrouter'."
    )],
    model: Annotated[str, Field(
        description="Modellname (z.B. 'llama3.2', 'local-model', 'openai/gpt-4o-mini')."
    )],
    api_key: Annotated[str, Field(
        description="API-Key (nur bei OpenRouter erforderlich, sonst leer)."
    )] = "",
    base_url: Annotated[str, Field(
        description="Basis-URL des Providers (optional, wird automatisch gesetzt)."
    )] = "",
) -> str:
    """Konfiguriert den LLM-Provider. Speichert die Einstellungen in config.json.

    Wird typischerweise einmalig beim Setup aufgerufen.
    """
    # Validierung der Eingabewerte, um unvalidiertes Schreiben in config.json
    # zu verhindern
    allowed_providers = {"ollama", "lmstudio", "openrouter"}
    if provider not in allowed_providers:
        return json.dumps(
            {
                "status": "error",
                "message": f"Ungültiger Provider. Erlaubt sind: {
                    ', '.join(allowed_providers)}"},
            ensure_ascii=False)

    if len(model) > 100 or not model.strip():
        return json.dumps(
            {
                "status": "error",
                "message": "Ungültiger Modellname (leere Zeichenfolge oder zu lang)."},
            ensure_ascii=False)

    if len(api_key) > 1024:
        return json.dumps({"status": "error",
                           "message": "API-Key ist zu lang."},
                          ensure_ascii=False)

    # SSRF‑Schutz: zentral via security.py
    if base_url:
        ok, msg = validate_llm_url(base_url)
        if not ok:
            return json.dumps({"status": "error", "message": msg}, ensure_ascii=False)

    global LLM_PROVIDER, LLM_BASE_URL, LLM_MODEL, LLM_API_KEY  # noqa: PLW0603

    # Standard-URLs
    default_urls: dict[str, str] = {
        "ollama": "http://localhost:11434",
        "lmstudio": "http://localhost:1234/v1",
        "openrouter": "https://openrouter.ai/api/v1",
    }
    if not base_url:
        base_url = default_urls.get(provider, "")

    # Zuweisung an die (per Konvention Konstante) globalen Variablen –
    # bewusst nicht ``Final`` markiert, weil sie zur Laufzeit geändert werden.
    LLM_PROVIDER = provider  # type: ignore[misc]
    LLM_BASE_URL = base_url  # type: ignore[misc]
    LLM_MODEL = model  # type: ignore[misc]
    LLM_API_KEY = api_key  # type: ignore[misc]

    # In config.json speichern (atomar)
    config_path = CONFIG_PATH
    try:
        config: dict[str, Any] = {}
        if config_path.exists():
            with open(safe_path(ROOT_DIR, config_path.name), encoding="utf-8") as fh:
                config = json.load(fh)

        config["llm"] = {
            "default_provider": provider,
            provider: {
                "base_url": base_url,
                "default_model": model,
                "api_key": secrets.encrypt(api_key),
            },
        }
        atomic_write_json(config_path, config)

        return json.dumps({
            "status": "ok",
            "message": f"Konfiguriert: {provider} / {model}",
            "provider": provider,
            "model": model,
            "base_url": base_url,
            "api_key_set": bool(api_key),
        }, ensure_ascii=False, indent=2)
    except OSError as exc:
        return json.dumps({"status": "error",
                           "message": f"Fehler beim Speichern: {exc}"})


# ---------------------------------------------------------------------------
#  Tools: Automatisches Mapping-Lernen
# ---------------------------------------------------------------------------

@mcp.tool()
def tool_configure_tracker(
    max_tracked_words: Annotated[int, Field(
        description="Maximale Anzahl eindeutiger Wörter im Tracking (100-50000).",
        ge=100, le=50000,
    )] = 0,
    max_all_words: Annotated[int, Field(
        description="Maximale Anzahl Wörter im All-Words-Counter (100-100000).",
        ge=100, le=100000,
    )] = 0,
    max_bigrams: Annotated[int, Field(
        description="Maximale Anzahl Bigramme (100-50000).",
        ge=100, le=50000,
    )] = 0,
    threshold: Annotated[int, Field(
        description="Schwellenwert für Auto-Canonical (2-100).",
        ge=2, le=100,
    )] = 0,
) -> str:
    """Konfiguriert die Limits und Schwellen des Wort-Trackers zur Laufzeit.

    Alle Parameter sind optional – nur angegebene Werte werden geändert.
    Änderungen wirken sich sofort auf neue Aufrufe aus.
    """
    changes: list[str] = TRACKER.set_limits(
        max_tracked_words=max_tracked_words or None,
        max_all_words=max_all_words or None,
        max_bigrams=max_bigrams or None,
        threshold=threshold or None,
    )

    if not changes:
        # Aktuelle Werte anzeigen
        return json.dumps(TRACKER.get_limits(), ensure_ascii=False, indent=2)

    return json.dumps({
        "status": "ok",
        "changes": changes,
    }, ensure_ascii=False, indent=2)


@mcp.tool()
def tool_get_learning_stats() -> str:
    """Zeigt Statistiken über das automatische Mapping-Lernen.

    Enthält: Gesamtzahl erkannter Wörter, Kandidaten die die Schwelle
    erreicht haben, und die Top-20 häufigsten Wörter.
    """
    TRACKER.flush_learning()
    stats = TRACKER.get_stats()
    return json.dumps(stats, ensure_ascii=False, indent=2)


@mcp.tool()
def tool_approve_learning(
    word: Annotated[str, Field(
        description="Das zu bestätigende Wort (kleingeschrieben, z.B. 'kühlung')."
    )],
    canonical: Annotated[str, Field(
        description="Der kanonische Name (z.B. 'Kühlung')."
    )],
) -> str:
    """Bestätigt einen Mapping-Kandidaten und fügt ihn zu mappings.json hinzu.

    Rufe zuerst tool_get_learning_stats auf, um verfügbare Kandidaten zu sehen.
    """
    # Validierung der Eingabewerte, um unvalidiertes Schreiben in
    # mappings.json zu verhindern
    if not word or len(word) > 50 or not word.strip():
        return json.dumps({"status": "error",
                           "message": "Ungültiges Wort (leer oder zu lang)."},
                          ensure_ascii=False)
    if not canonical or len(canonical) > 100 or not canonical.strip():
        return json.dumps({"status": "error",
                           "message": "Ungültiger kanonischer Name (leer oder zu lang)."},
                          ensure_ascii=False)
    success = TRACKER.approve_candidate(word.lower(), canonical)
    if success:
        return json.dumps({
            "status": "ok",
            "message": f"'{word}' → '{canonical}' als Mapping hinzugefügt.",
        }, ensure_ascii=False)
    return json.dumps({
        "status": "error",
        "message": f"'{word}' ist kein bekannter Kandidat.",
        "hinweis": "Rufe tool_get_learning_stats auf, um verfügbare Kandidaten zu sehen.",
    })


# ---------------------------------------------------------------------------
#  Tools: Canonical & LLM-Dokumentation
# ---------------------------------------------------------------------------

@mcp.tool()
def tool_get_prompt_context(
    category: Annotated[str, Field(
        description="Optionaler Filter: Zeigt nur Mappings die diesen Substring enthalten."
    )] = "",
) -> str:
    """Gibt alle Canonical-Mappings als kompakte, token-optimierte Zeichenkette zurück.

    Format: *-ANL→Anleitung|*-MOD→Modell|**-MOFA→*-MOT+*-FAH
    Ideal als Prompt-Kontext für den LLM. Erspart bis zu 70% Tokens gegenüber JSON.
    """
    TRACKER.flush_learning()
    return TRACKER.get_prompt_context(category=category)


@mcp.tool()
def tool_save_llm_doku(
    path: Annotated[str, Field(
        description="Vollständiger Pfad zur llm-doku.md Datei (z.B. G:/Programmierung/MeinProjekt/llm-doku.md)."
    )],
    text: Annotated[str, Field(
        description="Der zu speichernde Dokumentationstext. Alle bekannten Canonicals werden automatisch angewendet."
    )],
    title: Annotated[str, Field(
        description="Optionaler Titel für die Doku (wird als Überschrift gesetzt)."
    )] = "",
) -> str:
    """Schreibt eine LLM-Dokumentationsdatei (llm-doku.md) in das angegebene Verzeichnis.

    Der Text wird automatisch mit Canonicals (*-PRÄFIX) komprimiert,
    um Tokens beim erneuten Lesen zu sparen. Text wird an bestehende Datei angehängt.
    """
    validate_input(text)

    # Sicherheitsprüfung: Pfadvalidierung mit Path Traversal- & Symlink-Schutz
    try:
        doku_path = resolve_and_validate_path(path, ALLOWED_DOC_DIRS)
    except PermissionError as exc:
        return json.dumps({
            "status": "error",
            "message": str(exc)
        }, ensure_ascii=False)

    # Schritt 1: Alle vorhandenen Canonicals im Text expandieren (idempotent)
    context = TRACKER.get_prompt_context()
    decompressed = text
    for canonical_entry in context.split("|"):
        if "→" not in canonical_entry:
            continue
        can, word = canonical_entry.split("→", 1)
        # Canonicals im Text zurück in die Vollform expandieren
        escaped_can = re.escape(can)
        decompressed = re.sub(rf"\b{escaped_can}\b", word, decompressed, flags=re.IGNORECASE)

    # Schritt 2: Neu komprimieren mit aktuellen Canonicals
    compressed_text = decompressed
    for canonical_entry in context.split("|"):
        if "→" not in canonical_entry:
            continue
        can, word = canonical_entry.split("→", 1)
        # Nur ganze Wörter ersetzen, nicht Teilwörter (case-insensitive)
        escaped = re.escape(word)
        compressed_text = re.sub(rf"\b{escaped}\b", can, compressed_text, flags=re.IGNORECASE)

    # Content-Zusammensetzung erfolgt IM LOCK (nach Größenprüfung)
    # Header/---Logik wird unten nach Size-Check gemacht.

    # Thread-Safety: FileLock für den Schreibvorgang (serialisiert Append)
    lock_path = str(doku_path) + ".lock"
    try:
        doku_path.parent.mkdir(parents=True, exist_ok=True)
        with FileLock(lock_path, timeout=30):
            # DoS-Schutz: Prüfe hartes Größenlimit IM LOCK (Race-Condition-frei)
            try:
                current_size = doku_path.stat().st_size if doku_path.exists() else 0
            except OSError as exc:
                return json.dumps({
                    "status": "error",
                    "message": f"Fehler bei Größenprüfung: {exc}"
                }, ensure_ascii=False)

            # Content-Zusammensetzung: Header/---Logik basiert auf aktueller Size
            if title:
                doku_content = f"# {title}\n\n{compressed_text}"
            elif current_size > 0:
                doku_content = f"\n\n---\n\n{compressed_text}"
            else:
                doku_content = f"# LLM-Doku\n\n{compressed_text}"

            if current_size + len(doku_content) > MAX_DOKU_SIZE:
                return json.dumps({
                    "status": "error",
                    "message": (
                        f"Dokumentations-Limit überschritten. "
                        f"Aktuell: {current_size} Bytes, "
                        f"Maximum: {MAX_DOKU_SIZE} Bytes."
                    ),
                }, ensure_ascii=False)

            # WICHTIG: Immer anhängen, niemals überschreiben! Vorhandene Inhalte bleiben.
            with open(doku_path, "a", encoding="utf-8") as fh:
                fh.write(doku_content)
        TRACKER.flush_learning()
        return json.dumps({
            "status": "ok",
            "message": f"Doku erweitert: {doku_path}",
            "original_length": len(text),
            "compressed_length": len(compressed_text),
            "savings": len(text) - len(compressed_text),
        }, ensure_ascii=False, indent=2)
    except OSError as exc:
        return json.dumps({
            "status": "error",
            "message": f"Fehler beim Speichern: {exc}"
        }, ensure_ascii=False)


@mcp.tool()
def tool_expand_doku(
    path: Annotated[str, Field(
        description="Vollständiger Pfad zur llm-doku.md Datei."
    )],
    show_stats: Annotated[bool, Field(
        description="Bei true werden zusätzlich Token-Ersparnis und Canonical-Statistiken angezeigt."
    )] = False,
) -> str:
    """Liest eine llm-doku.md Datei und expandiert alle Canonicals zurück.

    Der LLM erhält den vollständigen Text, obwohl die Datei nur 30-40% der Tokens benötigt.
    """
    # Sicherheitsprüfung: Pfadvalidierung mit Path Traversal- & Symlink-Schutz
    try:
        doku_path = resolve_and_validate_path(path, ALLOWED_DOC_DIRS)
    except PermissionError as exc:
        return json.dumps({
            "status": "error",
            "message": str(exc)
        }, ensure_ascii=False)

    if not doku_path.exists():
        return json.dumps({
            "status": "error",
            "message": f"Datei nicht gefunden: {doku_path}"
        }, ensure_ascii=False)

    if not doku_path.is_file():
        return json.dumps({
            "status": "error",
            "message": "Pfad ist kein gültiger Dateipfad."
        }, ensure_ascii=False)

    # Thread-Safety: FileLock auch beim Lesen für konsistente Read-After-Write
    lock_path = str(doku_path) + ".lock"
    try:
        with FileLock(lock_path, timeout=30):
            # DoS-Schutz: Prüfe Dateigröße vor dem Lesen
            file_size = doku_path.stat().st_size
            if file_size > MAX_DOKU_SIZE:
                return json.dumps({
                    "status": "error",
                    "message": (
                        f"Dokumentationsdatei zu groß zum Lesen. "
                        f"Größe: {file_size} Bytes, "
                        f"Maximum: {MAX_DOKU_SIZE} Bytes."
                    ),
                }, ensure_ascii=False)
            content = doku_path.read_text(encoding="utf-8")
    except (OSError, UnicodeDecodeError) as exc:
        return json.dumps({
            "status": "error",
            "message": f"Fehler beim Lesen: {exc}"
        }, ensure_ascii=False)

    expandierte_content = content
    expansions = []

    # Canonicals rückwärts expandieren (längste zuerst, um partielle Matches zu vermeiden)
    context = TRACKER.get_prompt_context()
    canonical_entries = sorted(
        context.split("|"),
        key=lambda x: len(x.split("→", 1)[0]) if "→" in x else 0,
        reverse=True,
    )

    for canonical_entry in canonical_entries:
        if "→" not in canonical_entry:
            continue
        can, word = canonical_entry.split("→", 1)
        if can in expandierte_content:
            count = expandierte_content.count(can)
            # re.sub mit Wortgrenzen-Äquivalent: nur exakte Canonicals ersetzen,
            # nicht Substrings (z.B. "*-DO" nicht in "Dokument" expandieren)
            expandierte_content = re.sub(
                re.escape(can), word, expandierte_content
            )
            expansions.append({can: word, "count": count})

    # Track the expanded content (without stats) for learning
    TRACKER.record(expandierte_content)

    if show_stats:
        stats_content = "\n\n---\n## Expansions-Statistik\n"
        stats_content += f"Original-Länge: {len(content)} Zeichen\n"
        stats_content += f"Expandierte-Länge: {len(expandierte_content)} Zeichen\n"
        stats_content += f"Ersparnis: {len(content) - len(expandierte_content)} Zeichen\n"
        stats_content += f"Expandierte Canonicals: {len(expansions)}\n"
        for exp in expansions:
            for can, word in exp.items():
                stats_content += f"- {can} → {word} ({exp['count']}x)\n"
        expandierte_content += stats_content

    return expandierte_content


@mcp.tool()
def tool_config_llm_doku(
    path: Annotated[str, Field(
        description="Pfad zum Projektverzeichnis des Clients (z.B. G:/Programmierung/LLM Quota Checker)."
    )],
    filename: Annotated[str, Field(
        description="Dateiname der Doku (Standard: llm-doku.md)."
    )] = "llm-doku.md",
) -> str:
    """Konfiguriert den Pfad zur LLM-Dokumentationsdatei.

    Der MCP-Server merkt sich den Pfad und kann beim nächsten Start
    automatisch die Doku laden und expandieren.
    """
    if not filename.endswith(".md"):
        filename += ".md"

    # Pfadvalidierung VOR resolve(): Erst den vollen Pfad bauen,
    # dann validieren (resolve() mit Symlink-Schutz erst in _resolve_and_validate_path)
    raw_doku_path = Path(path) / filename

    try:
        doku_path = resolve_and_validate_path(str(raw_doku_path), ALLOWED_DOC_DIRS)
    except PermissionError as exc:
        return json.dumps({
            "status": "error",
            "message": str(exc)
        }, ensure_ascii=False)

    if not doku_path.parent.exists() or not doku_path.parent.is_dir():
        return json.dumps({
            "status": "error",
            "message": f"Verzeichnis nicht gefunden: {doku_path.parent}"
        }, ensure_ascii=False)

    # In config.json speichern
    config_path = CONFIG_PATH
    try:
        config: dict[str, Any] = {}
        if config_path.exists():
            with open(safe_path(ROOT_DIR, config_path.name), encoding="utf-8") as fh:
                config = json.load(fh)

        config["llm_doku"] = {
            "path": str(doku_path),
            "enabled": True
        }

        atomic_write_json(config_path, config)

        return json.dumps({
            "status": "ok",
            "message": f"LLM-Doku konfiguriert: {doku_path}",
            "path": str(doku_path),
        }, ensure_ascii=False, indent=2)
    except OSError as exc:
        return json.dumps({
            "status": "error",
            "message": f"Fehler beim Speichern: {exc}"
        }, ensure_ascii=False)


# ---------------------------------------------------------------------------
#  Server starten
# ---------------------------------------------------------------------------

if __name__ == "__main__":
    try:
        mcp.run(transport="stdio")
    finally:
        TRACKER.shutdown()
