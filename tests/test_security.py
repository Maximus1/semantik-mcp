"""
Tests für security.py des Semantik MCP Servers.

Testet:
  - Atomares JSON-Schreiben (_atomic_write_json)
  - Pfad-Traversal-Schutz mit Symlink-Auflösung (_resolve_and_validate_path)
  - Sichere Pfad-Kombination (_safe_path)
  - Eingabevalidierung (_validate_input)
  - SSRF-Guard (validate_llm_url)
  - Sicherheitskonstanten (MAX_DOKU_SIZE, MAX_INPUT_LENGTH)
"""

import json
import sys
from pathlib import Path
from unittest.mock import patch

import pytest

PROJECT_DIR = Path(__file__).parent.parent
if str(PROJECT_DIR) not in sys.path:
    sys.path.insert(0, str(PROJECT_DIR))

from mcp_server.security import (
    MAX_DOKU_SIZE,
    MAX_INPUT_LENGTH,
    atomic_write_json,
    resolve_and_validate_path,
    safe_path,
    validate_input,
    validate_llm_url,
)


# ---------------------------------------------------------------------------
#  Tests: Atomares JSON-Schreiben
# ---------------------------------------------------------------------------


class TestAtomicWriteJson:
    """Tests für atomic_write_json."""

    def test_schreibt_korrekt(self, tmp_path: Path) -> None:
        """Daten werden korrekt in die Datei geschrieben."""
        path = tmp_path / "test.json"
        data: dict[str, object] = {"key": "value", "number": 42}
        print(f"\n[Atomic-Write] Teste atomares Schreiben nach {path}")
        atomic_write_json(path, data)
        assert path.exists()
        with open(path, encoding="utf-8") as fh:
            loaded = json.load(fh)
        assert loaded == data

    def test_ueberschreibt_existierend(self, tmp_path: Path) -> None:
        """Existierende Datei wird atomar ersetzt."""
        path = tmp_path / "test.json"
        print("[Atomic-Write] Teste sicheres Überschreiben")
        path.write_text('{"old": true}', encoding="utf-8")
        data: dict[str, object] = {"new": True}
        atomic_write_json(path, data)
        with open(path, encoding="utf-8") as fh:
            loaded = json.load(fh)
        assert loaded == {"new": True}

    def test_keine_korrupte_datei_bei_fehler(self, tmp_path: Path) -> None:
        """Bei Fehler bleibt die alte Datei unverändert (keine Korruption)."""
        path = tmp_path / "test.json"
        path.write_text('{"safe": true}', encoding="utf-8")
        with patch("mcp_server.security.json.dump", side_effect=OSError("Disk full")):
            with pytest.raises(OSError):
                atomic_write_json(path, {"fail": True})
        # Alte Datei muss unverändert sein
        with open(path, encoding="utf-8") as fh:
            loaded = json.load(fh)
        assert loaded == {"safe": True}
        # Temp-Dateien dürfen nicht zurückbleiben
        tmp_files = list(tmp_path.glob("*.tmp"))
        assert len(tmp_files) == 0


# ---------------------------------------------------------------------------
#  Tests: Pfad-Traversal-Schutz
# ---------------------------------------------------------------------------


class TestResolveAndValidatePath:
    """Tests für resolve_and_validate_path."""

    def test_erlaubter_pfad(self, tmp_path: Path) -> None:
        """Pfad innerhalb eines erlaubten Verzeichnisses wird akzeptiert."""
        allowed: tuple[Path, ...] = (tmp_path,)
        target = tmp_path / "llm-doku.md"
        print(f"\n[Path-Security] Validiere erlaubten Pfad: {target}")
        result = resolve_and_validate_path(str(target), allowed)
        assert result == target.resolve()

    def test_relativer_pfad_abgelehnt(self, tmp_path: Path) -> None:
        """Relative Pfade werden abgelehnt."""
        allowed: tuple[Path, ...] = (tmp_path,)
        print("[Path-Security] Prüfe Ablehnung eines relativen Pfades")
        with pytest.raises(PermissionError, match="Relativer Pfad nicht erlaubt"):
            resolve_and_validate_path("relative/path.md", allowed)

    def test_path_traversal_abgelehnt(self, tmp_path: Path) -> None:
        """Path Traversal über .. wird abgelehnt."""
        allowed: tuple[Path, ...] = (tmp_path,)
        target = tmp_path / ".." / "sehr_kritisch.md"
        print("[Path-Security] Prüfe Schutz gegen Path-Traversal (..)")
        with pytest.raises(PermissionError, match="außerhalb erlaubter Verzeichnisse"):
            resolve_and_validate_path(str(target), allowed)

    def test_symlink_ausserhalb_abgelehnt(self, tmp_path: Path) -> None:
        """Symlinks, die aus dem erlaubten Verzeichnis zeigen, werden abgelehnt."""
        allowed: tuple[Path, ...] = (tmp_path,)
        outside = tmp_path.parent / "outside.md"
        outside.write_text("secret", encoding="utf-8")
        symlink = tmp_path / "trap.md"
        try:
            symlink.symlink_to(outside)
            print("[Path-Security] Teste Symlink-Schutz")
        except OSError:
            pytest.skip("Symlinks nicht unterstützt auf diesem System")

        with pytest.raises(PermissionError, match="außerhalb erlaubter Verzeichnisse"):
            resolve_and_validate_path(str(symlink), allowed)


class TestSafePath:
    """Tests für safe_path."""

    def test_erlaubter_pfad(self, tmp_path: Path) -> None:
        """Datei innerhalb des Basisverzeichnisses ist OK."""
        result = safe_path(tmp_path, "config.json")
        assert result == (tmp_path / "config.json").resolve()

    def test_path_traversal_abgelehnt(self, tmp_path: Path) -> None:
        """Path Traversal im Dateinamen wird abgelehnt."""
        with pytest.raises(PermissionError, match="Unzulässiger Pfadzugriff"):
            safe_path(tmp_path, "../../etc/passwd")


# ---------------------------------------------------------------------------
#  Tests: Eingabevalidierung
# ---------------------------------------------------------------------------


class TestValidateInput:
    """Tests für validate_input."""

    def test_leerer_text_abgelehnt(self) -> None:
        """Leerer Text wirft ValueError."""
        print("\n[Input-Val] Prüfe Ablehnung von leerem Text")
        with pytest.raises(ValueError, match="darf nicht leer sein"):
            validate_input("")

    def test_whitespace_text_abgelehnt(self) -> None:
        """Nur Whitespace wirft ValueError."""
        print("[Input-Val] Prüfe Ablehnung von reinem Whitespace")
        with pytest.raises(ValueError, match="darf nicht leer sein"):
            validate_input("   \n\t  ")

    def test_zu_lang_abgelehnt(self) -> None:
        """Text über max_length wirft ValueError."""
        print(f"[Input-Val] Prüfe Limit-Check bei > {MAX_INPUT_LENGTH} Zeichen")
        with pytest.raises(ValueError, match="zu lang"):
            validate_input("x" * (MAX_INPUT_LENGTH + 1))

    def test_valid_input(self) -> None:
        """Gültiger Text wird unverändert zurückgegeben."""
        result = validate_input("gültiger Text")
        assert result == "gültiger Text"


# ---------------------------------------------------------------------------
#  Tests: SSRF-Guard
# ---------------------------------------------------------------------------


class TestValidateLlmUrl:
    """Tests für validate_llm_url (SSRF-Schutz)."""

    def test_erlaubte_url(self) -> None:
        """Lokale URLs sind erlaubt."""
        print("\n[SSRF-Guard] Prüfe Erlaubnis für localhost")
        ok, msg = validate_llm_url("http://localhost:11434")
        assert ok is True
        assert msg == "ok"

    def test_openrouter_erlaubt(self) -> None:
        """OpenRouter ist erlaubt."""
        print("[SSRF-Guard] Prüfe Erlaubnis für openrouter.ai")
        ok, msg = validate_llm_url("https://openrouter.ai/api/v1")
        assert ok is True
        assert msg == "ok"

    def test_unerlaubter_host(self) -> None:
        """Externe Hosts werden abgelehnt."""
        print("[SSRF-Guard] Prüfe Blockierung von externem evil.com")
        ok, msg = validate_llm_url("http://evil.com/api")
        assert ok is False
        assert "Host nicht erlaubt" in msg

    def test_invalid_schema(self) -> None:
        """Nur http/https sind erlaubt."""
        ok, msg = validate_llm_url("ftp://localhost")
        assert ok is False
        assert "Schema ungültig" in msg

    def test_url_zu_lang(self) -> None:
        """Übermäßig lange URLs werden abgelehnt."""
        ok, msg = validate_llm_url("http://localhost/" + "a" * 300)
        assert ok is False
        assert "zu lang" in msg


# ---------------------------------------------------------------------------
#  Tests: Konstanten
# ---------------------------------------------------------------------------


class TestConstants:
    """Tests für Sicherheitskonstanten."""

    def test_max_doku_size(self) -> None:
        """MAX_DOKU_SIZE ist auf 10 MB gesetzt."""
        assert MAX_DOKU_SIZE == 10_000_000

    def test_max_input_length(self) -> None:
        """MAX_INPUT_LENGTH ist sinnvoll gesetzt."""
        assert MAX_INPUT_LENGTH == 100_000

if __name__ == "__main__":
    sys.exit(pytest.main([__file__, "-s"]))
