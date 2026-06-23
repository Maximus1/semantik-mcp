"""
Sicherheits- und I/O-Hilfsfunktionen für den Semantik MCP Server.

Kapselt:
  - Atomares JSON-Schreiben
  - Pfad-Traversal-Schutz (Path Validation)
  - Eingabevalidierung
  - LLM-URL-Validierung (SSRF-Guard)
"""

import json
import logging
import os
import re
import tempfile
import tiktoken
from pathlib import Path
from typing import Any

logger = logging.getLogger(__name__)

MAX_INPUT_LENGTH: int = 100_000
MAX_DOKU_SIZE: int = 10_000_000  # 10 MB Hard-Limit für llm-doku.md

_ALLOWED_HOSTS: set[str] = {
    "localhost",
    "127.0.0.1",
    "::1",
    "openrouter.ai",
    "api.openrouter.ai",
}


def atomic_write_json(path: Path, data: dict[str, Any]) -> None:
    """
    Schreibt JSON-Daten atomar mittels Write-to-Temp + os.replace.
    Verhindert Dateikorruption bei Absturz während des Schreibvorgangs.
    Sorgt mit fsync für maximale Persistenzsicherheit.
    """
    # Stelle sicher, dass das Elternverzeichnis existiert
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp_fd, tmp_name = tempfile.mkstemp(
        suffix=".tmp",
        prefix=path.name + ".",
        dir=str(path.parent),
    )
    try:
        with os.fdopen(tmp_fd, "w", encoding="utf-8") as fh:
            json.dump(data, fh, ensure_ascii=False, indent=2)
            fh.flush()
            os.fsync(fh.fileno())
        os.replace(tmp_name, str(path))
        
        # POSIX-Compliance: Synchronisiere das Elternverzeichnis
        if os.name == 'posix':
            dir_fd = os.open(str(path.parent), os.O_RDONLY)
            try:
                os.fsync(dir_fd)
            finally:
                os.close(dir_fd)
                
    except (OSError, IOError, TypeError) as exc:
        logger.error("Atomares Schreiben von %s fehlgeschlagen: %s", path, exc)
        try:
            os.unlink(tmp_name)
        except OSError:
            pass
        raise IOError(f"Dateizugriffsfehler beim atomaren Schreiben: {exc}") from exc


def resolve_and_validate_path(
    raw_path: str, allowed_dirs: tuple[Path, ...]
) -> Path:
    """
    Löst Pfad absolut auf (mit realpath, einschließlich Symlinks).
    Prüft ob der Pfad innerhalb eines erlaubten Basisverzeichnisses liegt.

    Raises:
        PermissionError: Bei Path Traversal oder unzulässigem Zielverzeichnis.
    """
    raw = Path(raw_path)

    # Frühe Prüfung: Relative Pfade ablehnen, BEVOR resolve() sie absolut macht
    if not raw.is_absolute():
        raise PermissionError(f"Relativer Pfad nicht erlaubt: {raw_path}")

    try:
        target = raw.resolve()
        # Auflösung von Symlinks über realpath (zusätzlich zu resolve)
        real_target = os.path.realpath(target)
        real_target_path = Path(real_target).resolve()
    except OSError as exc:
        raise PermissionError(
            f"Pfad konnte nicht aufgelöst werden: {raw_path} ({exc})"
        ) from exc

    allowed = False
    for base in allowed_dirs:
        try:
            real_base = Path(os.path.realpath(base)).resolve()
            real_target_path.relative_to(real_base)
            allowed = True
            break
        except ValueError:
            continue

    if not allowed:
        raise PermissionError(
            f"Pfad liegt außerhalb erlaubter Verzeichnisse: {raw_path}"
        )

    return real_target_path


def safe_path(base: Path, filename: str) -> Path:
    """
    Verhindert Path Traversal, indem sichergestellt wird, dass die
    resultierende Datei innerhalb des Basisverzeichnisses liegt.
    """
    resolved_base = base.resolve()
    target_path = (base / filename).resolve()
    if not target_path.is_relative_to(resolved_base):
        raise PermissionError(f"Unzulässiger Pfadzugriff: {filename}")
    return target_path


def validate_input(text: str, max_length: int = MAX_INPUT_LENGTH) -> str:
    """Validiert Eingabe auf Länge und leere Strings."""
    if not text or not text.strip():
        raise ValueError("Eingabe-Text darf nicht leer sein.")
    if len(text) > max_length:
        raise ValueError(
            f"Eingabe-Text zu lang ({len(text)} Zeichen). "
            f"Maximum: {max_length} Zeichen."
        )
    return text


def estimate_tokens(text: str) -> int:
    """
    Misst die Token-Anzahl eines Textes via tiktoken.
    Nutzt 'o200k_base' (GPT-4o) als Referenz für die Messung.
    """
    if not text:
        return 0

    # Statische Variable zur Vermeidung von Re-Initialisierung des Encodings
    if not hasattr(estimate_tokens, "_enc"):
        setattr(estimate_tokens, "_enc", tiktoken.get_encoding("o200k_base"))
    
    enc = getattr(estimate_tokens, "_enc")
    return len(enc.encode(text))


def validate_llm_url(url: str) -> tuple[bool, str]:
    """
    Prüft ob eine URL zum LLM-Provider erlaubt ist (SSRF-Guard).

    Returns:
        (True, "ok") wenn gültig, sonst (False, Fehlermeldung).
    """
    if not url.startswith(("http://", "https://")):
        return False, "Schema ungültig – URL muss mit http:// oder https:// beginnen"
    if len(url) > 255:
        return False, "URL zu lang"
    # Erlaubte URL-Zeichen: alphanumerisch, Schema-Teile, Query (?=&), Fragment (#),
    # URL-Encoding (%), und gängige Sonderzeichen in Query-Strings
    if not re.fullmatch(r"[A-Za-z0-9:/._?%#@!$&'()*+,;=\-\[\]~]+", url):
        return False, "URL enthält ungültige Zeichen"
    try:
        from urllib.parse import urlparse
        parsed = urlparse(url)
        host = parsed.hostname or ""
        if host not in _ALLOWED_HOSTS:
            return False, "Host nicht erlaubt – URL verweist auf einen nicht erlaubten Host"
    except (ValueError, AttributeError):
        return False, "URL-Format ungültig"
    return True, "ok"
