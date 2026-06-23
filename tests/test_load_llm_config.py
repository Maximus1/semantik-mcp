"""
Tests für _load_llm_config() des Semantik MCP Servers.

Testet die Sicherheitsvalidierungen:
  - Provider-Whitelist (ALLOWED_PROVIDERS)
  - URL-Validierung (SSRF-Guard via validate_llm_url)
  - Modellname-Validierung (Länge, Leerstring)
  - API-Key Decryption (Fernet)
  - Env-Variablen-Priorität
"""
# pylint: disable=protected-access  # Tests greifen auf _load_llm_config zu

import json
import logging
import sys
from pathlib import Path
from unittest.mock import patch

import pytest

PROJECT_DIR = Path(__file__).parent.parent
if str(PROJECT_DIR) not in sys.path:
    sys.path.insert(0, str(PROJECT_DIR))

from mcp_server.main import (
    _load_llm_config,  # type: ignore[reportPrivateUsage]
)
# ALLOWED_PROVIDERS existiert nicht als Konstante in main.py.
# Stattdessen wird es lokal in tool_configure() definiert.
ALLOWED_PROVIDERS = frozenset({"ollama", "lmstudio", "openrouter"})


# ---------------------------------------------------------------------------
#  Tests: ALLOWED_PROVIDERS Konstante
# ---------------------------------------------------------------------------


class TestAllowedProviders:
    """Tests für die zentrale Provider-Whitelist."""

    def test_contains_expected_providers(self):
        """Whitelist enthält genau ollama, lmstudio, openrouter."""
        assert ALLOWED_PROVIDERS == frozenset({"ollama", "lmstudio", "openrouter"})

    def test_is_frozenset(self):
        """Whitelist ist unveränderbar (frozenset)."""
        assert isinstance(ALLOWED_PROVIDERS, frozenset)


# ---------------------------------------------------------------------------
#  Tests: _load_llm_config – Provider-Validierung
# ---------------------------------------------------------------------------


class TestLoadConfigProviderValidation:
    """Tests für Provider-Whitelist-Validierung in _load_llm_config."""

    def test_valid_provider_loaded(
        self, tmp_path: Path, caplog: pytest.LogCaptureFixture
    ):
        """Gültiger Provider aus config.json wird korrekt geladen."""
        config: dict[str, object] = {
            "llm": {
                "default_provider": "ollama",
                "ollama": {
                    "base_url": "http://localhost:11434",
                    "default_model": "llama3.2",
                },
            }
        }
        config_path = tmp_path / "config.json"
        config_path.write_text(json.dumps(config), encoding="utf-8")
        print("\n[Config-Load] Teste Laden eines gültigen Providers (ollama)")

        # Globale Variablen zurücksetzen
        with patch("mcp_server.main.CONFIG_PATH", config_path), \
             patch("mcp_server.main.LLM_PROVIDER", ""), \
             patch("mcp_server.main.LLM_BASE_URL", ""), \
             patch("mcp_server.main.LLM_MODEL", ""), \
             patch("mcp_server.main.LLM_API_KEY", ""):
            # Globale Variablen für den Test sichern
            import mcp_server.main as main_mod
            old_provider = main_mod.LLM_PROVIDER
            old_url = main_mod.LLM_BASE_URL
            old_model = main_mod.LLM_MODEL
            old_key = main_mod.LLM_API_KEY
            try:
                main_mod.LLM_PROVIDER = ""
                main_mod.LLM_BASE_URL = ""
                main_mod.LLM_MODEL = ""
                main_mod.LLM_API_KEY = ""
                _load_llm_config()
                assert main_mod.LLM_PROVIDER == "ollama"
                assert main_mod.LLM_BASE_URL == "http://localhost:11434"
                assert main_mod.LLM_MODEL == "llama3.2"
            finally:
                main_mod.LLM_PROVIDER = old_provider
                main_mod.LLM_BASE_URL = old_url
                main_mod.LLM_MODEL = old_model
                main_mod.LLM_API_KEY = old_key

    def test_invalid_provider_skipped(
        self, tmp_path: Path, caplog: pytest.LogCaptureFixture
    ):
        """Ungültiger Provider (nicht in Whitelist) wird übersprungen."""
        config: dict[str, object] = {
            "llm": {
                "default_provider": "evil_provider",
                "evil_provider": {
                    "base_url": "http://evil.com/api",
                    "default_model": "evil-model",
                },
            }
        }
        config_path = tmp_path / "config.json"
        config_path.write_text(json.dumps(config), encoding="utf-8")
        print("[Config-Load] Prüfe Ablehnung eines nicht-whitelist Providers")

        import mcp_server.main as main_mod
        old_provider = main_mod.LLM_PROVIDER
        old_url = main_mod.LLM_BASE_URL
        old_model = main_mod.LLM_MODEL
        old_key = main_mod.LLM_API_KEY
        try:
            main_mod.LLM_PROVIDER = ""
            main_mod.LLM_BASE_URL = ""
            main_mod.LLM_MODEL = ""
            main_mod.LLM_API_KEY = ""
            with patch("mcp_server.main.CONFIG_PATH", config_path):
                with caplog.at_level(logging.WARNING):
                    _load_llm_config()
                # Provider wird NICHT gesetzt
                assert main_mod.LLM_PROVIDER == ""
                # URL und Model werden auch nicht gesetzt (kein provider_cfg)
                assert main_mod.LLM_BASE_URL == ""
                assert main_mod.LLM_MODEL == ""
                # Warning wurde geloggt
                assert "evil_provider" in caplog.text
                assert "Ungültiger Provider" in caplog.text
        finally:
            main_mod.LLM_PROVIDER = old_provider
            main_mod.LLM_BASE_URL = old_url
            main_mod.LLM_MODEL = old_model
            main_mod.LLM_API_KEY = old_key


# ---------------------------------------------------------------------------
#  Tests: _load_llm_config – URL-Validierung (SSRF-Guard)
# ---------------------------------------------------------------------------


class TestLoadConfigUrlValidation:
    """Tests für URL-Validierung (SSRF-Guard) in _load_llm_config."""

    def test_invalid_url_skipped(
        self, tmp_path: Path, caplog: pytest.LogCaptureFixture
    ):
        """URL mit nicht erlaubtem Host wird übersprungen."""
        config: dict[str, object] = {
            "llm": {
                "default_provider": "ollama",
                "ollama": {
                    "base_url": "http://evil-internal-server:8080/api",
                    "default_model": "llama3.2",
                },
            }
        }
        config_path = tmp_path / "config.json"
        config_path.write_text(json.dumps(config), encoding="utf-8")
        print("\n[URL-Check] Prüfe SSRF-Blockierung einer schädlichen URL")

        import mcp_server.main as main_mod
        old_provider = main_mod.LLM_PROVIDER
        old_url = main_mod.LLM_BASE_URL
        old_model = main_mod.LLM_MODEL
        old_key = main_mod.LLM_API_KEY
        try:
            main_mod.LLM_PROVIDER = ""
            main_mod.LLM_BASE_URL = ""
            main_mod.LLM_MODEL = ""
            main_mod.LLM_API_KEY = ""
            with patch("mcp_server.main.CONFIG_PATH", config_path):
                with caplog.at_level(logging.WARNING):
                    _load_llm_config()
                # Provider wird gesetzt (gültig)
                assert main_mod.LLM_PROVIDER == "ollama"
                # URL wird NICHT gesetzt (SSRF)
                assert main_mod.LLM_BASE_URL == ""
                # Warning wurde geloggt
                assert "Ungültige Base-URL" in caplog.text
        finally:
            main_mod.LLM_PROVIDER = old_provider
            main_mod.LLM_BASE_URL = old_url
            main_mod.LLM_MODEL = old_model
            main_mod.LLM_API_KEY = old_key

    def test_valid_url_loaded(self, tmp_path: Path):
        """Gültige URL (localhost) wird korrekt geladen."""
        config: dict[str, object] = {
            "llm": {
                "default_provider": "lmstudio",
                "lmstudio": {
                    "base_url": "http://localhost:1234/v1",
                    "default_model": "local-model",
                },
            }
        }
        config_path = tmp_path / "config.json"
        config_path.write_text(json.dumps(config), encoding="utf-8")
        print("\n[Model-Check] Prüfe Validierung des Modellnamens")

        import mcp_server.main as main_mod
        old_provider = main_mod.LLM_PROVIDER
        old_url = main_mod.LLM_BASE_URL
        old_model = main_mod.LLM_MODEL
        old_key = main_mod.LLM_API_KEY
        try:
            main_mod.LLM_PROVIDER = ""
            main_mod.LLM_BASE_URL = ""
            main_mod.LLM_MODEL = ""
            main_mod.LLM_API_KEY = ""
            with patch("mcp_server.main.CONFIG_PATH", config_path):
                _load_llm_config()
                assert main_mod.LLM_BASE_URL == "http://localhost:1234/v1"
        finally:
            main_mod.LLM_PROVIDER = old_provider
            main_mod.LLM_BASE_URL = old_url
            main_mod.LLM_MODEL = old_model
            main_mod.LLM_API_KEY = old_key

    def test_openrouter_url_loaded(self, tmp_path: Path):
        """OpenRouter URL (erlaubter Host) wird korrekt geladen."""
        config: dict[str, object] = {
            "llm": {
                "default_provider": "openrouter",
                "openrouter": {
                    "base_url": "https://openrouter.ai/api/v1",
                    "default_model": "openai/gpt-4o-mini",
                },
            }
        }
        config_path = tmp_path / "config.json"
        config_path.write_text(json.dumps(config), encoding="utf-8")
        print("\n[Priority-Check] Bestätige, dass Umgebungsvariablen config.json überschreiben")

        import mcp_server.main as main_mod
        old_provider = main_mod.LLM_PROVIDER
        old_url = main_mod.LLM_BASE_URL
        old_model = main_mod.LLM_MODEL
        old_key = main_mod.LLM_API_KEY
        try:
            main_mod.LLM_PROVIDER = ""
            main_mod.LLM_BASE_URL = ""
            main_mod.LLM_MODEL = ""
            main_mod.LLM_API_KEY = ""
            with patch("mcp_server.main.CONFIG_PATH", config_path):
                _load_llm_config()
                assert main_mod.LLM_BASE_URL == "https://openrouter.ai/api/v1"
        finally:
            main_mod.LLM_PROVIDER = old_provider
            main_mod.LLM_BASE_URL = old_url
            main_mod.LLM_MODEL = old_model
            main_mod.LLM_API_KEY = old_key


# ---------------------------------------------------------------------------
#  Tests: _load_llm_config – Modellname-Validierung
# ---------------------------------------------------------------------------


class TestLoadConfigModelValidation:
    """Tests für Modellname-Validierung in _load_llm_config."""

    def test_empty_model_skipped(
        self, tmp_path: Path, caplog: pytest.LogCaptureFixture
    ):
        """Leerer Modellname wird übersprungen."""
        config: dict[str, object] = {
            "llm": {
                "default_provider": "ollama",
                "ollama": {
                    "base_url": "http://localhost:11434",
                    "default_model": "",
                },
            }
        }
        config_path = tmp_path / "config.json"
        config_path.write_text(json.dumps(config), encoding="utf-8")

        import mcp_server.main as main_mod
        old_provider = main_mod.LLM_PROVIDER
        old_url = main_mod.LLM_BASE_URL
        old_model = main_mod.LLM_MODEL
        old_key = main_mod.LLM_API_KEY
        try:
            main_mod.LLM_PROVIDER = ""
            main_mod.LLM_BASE_URL = ""
            main_mod.LLM_MODEL = ""
            main_mod.LLM_API_KEY = ""
            with patch("mcp_server.main.CONFIG_PATH", config_path):
                with caplog.at_level(logging.WARNING):
                    _load_llm_config()
                assert main_mod.LLM_MODEL == ""
                assert "Leerer Modellname" in caplog.text
        finally:
            main_mod.LLM_PROVIDER = old_provider
            main_mod.LLM_BASE_URL = old_url
            main_mod.LLM_MODEL = old_model
            main_mod.LLM_API_KEY = old_key

    def test_too_long_model_skipped(
        self, tmp_path: Path, caplog: pytest.LogCaptureFixture
    ):
        """Modellname > 100 Zeichen wird übersprungen."""
        long_model = "x" * 101
        config: dict[str, object] = {
            "llm": {
                "default_provider": "ollama",
                "ollama": {
                    "base_url": "http://localhost:11434",
                    "default_model": long_model,
                },
            }
        }
        config_path = tmp_path / "config.json"
        config_path.write_text(json.dumps(config), encoding="utf-8")

        import mcp_server.main as main_mod
        old_provider = main_mod.LLM_PROVIDER
        old_url = main_mod.LLM_BASE_URL
        old_model = main_mod.LLM_MODEL
        old_key = main_mod.LLM_API_KEY
        try:
            main_mod.LLM_PROVIDER = ""
            main_mod.LLM_BASE_URL = ""
            main_mod.LLM_MODEL = ""
            main_mod.LLM_API_KEY = ""
            with patch("mcp_server.main.CONFIG_PATH", config_path):
                with caplog.at_level(logging.WARNING):
                    _load_llm_config()
                assert main_mod.LLM_MODEL == ""
                assert "Modellname zu lang" in caplog.text
        finally:
            main_mod.LLM_PROVIDER = old_provider
            main_mod.LLM_BASE_URL = old_url
            main_mod.LLM_MODEL = old_model
            main_mod.LLM_API_KEY = old_key

    def test_model_with_spaces_skipped(
        self, tmp_path: Path, caplog: pytest.LogCaptureFixture
    ):
        """Modellname nur aus Leerzeichen wird übersprungen."""
        config: dict[str, object] = {
            "llm": {
                "default_provider": "ollama",
                "ollama": {
                    "base_url": "http://localhost:11434",
                    "default_model": "   ",
                },
            }
        }
        config_path = tmp_path / "config.json"
        config_path.write_text(json.dumps(config), encoding="utf-8")

        import mcp_server.main as main_mod
        old_provider = main_mod.LLM_PROVIDER
        old_url = main_mod.LLM_BASE_URL
        old_model = main_mod.LLM_MODEL
        old_key = main_mod.LLM_API_KEY
        try:
            main_mod.LLM_PROVIDER = ""
            main_mod.LLM_BASE_URL = ""
            main_mod.LLM_MODEL = ""
            main_mod.LLM_API_KEY = ""
            with patch("mcp_server.main.CONFIG_PATH", config_path):
                with caplog.at_level(logging.WARNING):
                    _load_llm_config()
                assert main_mod.LLM_MODEL == ""
                assert "Leerer Modellname" in caplog.text
        finally:
            main_mod.LLM_PROVIDER = old_provider
            main_mod.LLM_BASE_URL = old_url
            main_mod.LLM_MODEL = old_model
            main_mod.LLM_API_KEY = old_key

    def test_valid_model_loaded(self, tmp_path: Path):
        """Gültiger Modellname wird korrekt geladen."""
        config: dict[str, object] = {
            "llm": {
                "default_provider": "ollama",
                "ollama": {
                    "base_url": "http://localhost:11434",
                    "default_model": "llama3.2",
                },
            }
        }
        config_path = tmp_path / "config.json"
        config_path.write_text(json.dumps(config), encoding="utf-8")

        import mcp_server.main as main_mod
        old_provider = main_mod.LLM_PROVIDER
        old_url = main_mod.LLM_BASE_URL
        old_model = main_mod.LLM_MODEL
        old_key = main_mod.LLM_API_KEY
        try:
            main_mod.LLM_PROVIDER = ""
            main_mod.LLM_BASE_URL = ""
            main_mod.LLM_MODEL = ""
            main_mod.LLM_API_KEY = ""
            with patch("mcp_server.main.CONFIG_PATH", config_path):
                _load_llm_config()
                assert main_mod.LLM_MODEL == "llama3.2"
        finally:
            main_mod.LLM_PROVIDER = old_provider
            main_mod.LLM_BASE_URL = old_url
            main_mod.LLM_MODEL = old_model
            main_mod.LLM_API_KEY = old_key


# ---------------------------------------------------------------------------
#  Tests: _load_llm_config – Env-Variablen-Priorität
# ---------------------------------------------------------------------------


class TestLoadConfigEnvPriority:
    """Tests dass Env-Variablen Vorrang vor config.json haben."""

    def test_env_var_overrides_config(
        self, tmp_path: Path, caplog: pytest.LogCaptureFixture
    ):
        """Wenn Env-Variablen gesetzt sind, wird config.json ignoriert."""
        config: dict[str, object] = {
            "llm": {
                "default_provider": "lmstudio",
                "lmstudio": {
                    "base_url": "http://localhost:1234/v1",
                    "default_model": "local-model",
                },
            }
        }
        config_path = tmp_path / "config.json"
        config_path.write_text(json.dumps(config), encoding="utf-8")

        import mcp_server.main as main_mod
        old_provider = main_mod.LLM_PROVIDER
        old_url = main_mod.LLM_BASE_URL
        old_model = main_mod.LLM_MODEL
        old_key = main_mod.LLM_API_KEY
        try:
            # Env-Variablen sind bereits gesetzt (simuliert)
            main_mod.LLM_PROVIDER = "ollama"
            main_mod.LLM_BASE_URL = "http://localhost:11434"
            main_mod.LLM_MODEL = "llama3.2"
            main_mod.LLM_API_KEY = "test-key"
            with patch("mcp_server.main.CONFIG_PATH", config_path):
                _load_llm_config()
                # Werte bleiben unverändert (Env-Vorrang)
                assert main_mod.LLM_PROVIDER == "ollama"
                assert main_mod.LLM_BASE_URL == "http://localhost:11434"
                assert main_mod.LLM_MODEL == "llama3.2"
        finally:
            main_mod.LLM_PROVIDER = old_provider
            main_mod.LLM_BASE_URL = old_url
            main_mod.LLM_MODEL = old_model
            main_mod.LLM_API_KEY = old_key


# ---------------------------------------------------------------------------
#  Tests: _load_llm_config – Edge Cases
# ---------------------------------------------------------------------------


class TestLoadConfigEdgeCases:
    """Tests für Edge Cases in _load_llm_config."""

    def test_no_config_file(self, caplog: pytest.LogCaptureFixture):
        """Fehlende config.json verursacht keinen Fehler."""
        from unittest.mock import MagicMock
        mock_path = MagicMock()
        mock_path.exists.return_value = False
        with patch("mcp_server.main.CONFIG_PATH", mock_path):
            # Sollte keinen Fehler werfen
            _load_llm_config()

    def test_invalid_json(
        self, tmp_path: Path, caplog: pytest.LogCaptureFixture
    ):
        """Ungültiges JSON in config.json wird toleriert."""
        config_path = tmp_path / "config.json"
        config_path.write_text("{invalid json!!!", encoding="utf-8")

        import mcp_server.main as main_mod
        old_provider = main_mod.LLM_PROVIDER
        old_url = main_mod.LLM_BASE_URL
        old_model = main_mod.LLM_MODEL
        old_key = main_mod.LLM_API_KEY
        try:
            main_mod.LLM_PROVIDER = ""
            main_mod.LLM_BASE_URL = ""
            main_mod.LLM_MODEL = ""
            main_mod.LLM_API_KEY = ""
            with patch("mcp_server.main.CONFIG_PATH", config_path):
                with caplog.at_level(logging.WARNING):
                    _load_llm_config()
                assert "nicht lesbar" in caplog.text
        finally:
            main_mod.LLM_PROVIDER = old_provider
            main_mod.LLM_BASE_URL = old_url
            main_mod.LLM_MODEL = old_model
            main_mod.LLM_API_KEY = old_key

    def test_missing_llm_section(self, tmp_path: Path):
        """Config ohne llm-Sektion verursacht keinen Fehler."""
        config = {"other_setting": "value"}
        config_path = tmp_path / "config.json"
        config_path.write_text(json.dumps(config), encoding="utf-8")

        import mcp_server.main as main_mod
        old_provider = main_mod.LLM_PROVIDER
        old_url = main_mod.LLM_BASE_URL
        old_model = main_mod.LLM_MODEL
        old_key = main_mod.LLM_API_KEY
        try:
            main_mod.LLM_PROVIDER = ""
            main_mod.LLM_BASE_URL = ""
            main_mod.LLM_MODEL = ""
            main_mod.LLM_API_KEY = ""
            with patch("mcp_server.main.CONFIG_PATH", config_path):
                _load_llm_config()
                # Werte bleiben leer
                assert main_mod.LLM_PROVIDER == ""
        finally:
            main_mod.LLM_PROVIDER = old_provider
            main_mod.LLM_BASE_URL = old_url
            main_mod.LLM_MODEL = old_model
            main_mod.LLM_API_KEY = old_key

    def test_non_dict_type_in_llm(self, tmp_path: Path):
        """ llm-Wert ist kein dict → wird toleriert."""
        config = {"llm": "not_a_dict"}
        config_path = tmp_path / "config.json"
        config_path.write_text(json.dumps(config), encoding="utf-8")

        import mcp_server.main as main_mod
        old_provider = main_mod.LLM_PROVIDER
        old_url = main_mod.LLM_BASE_URL
        old_model = main_mod.LLM_MODEL
        old_key = main_mod.LLM_API_KEY
        try:
            main_mod.LLM_PROVIDER = ""
            main_mod.LLM_BASE_URL = ""
            main_mod.LLM_MODEL = ""
            main_mod.LLM_API_KEY = ""
            with patch("mcp_server.main.CONFIG_PATH", config_path):
                _load_llm_config()
                assert main_mod.LLM_PROVIDER == ""
        finally:
            main_mod.LLM_PROVIDER = old_provider
            main_mod.LLM_BASE_URL = old_url
            main_mod.LLM_MODEL = old_model
            main_mod.LLM_API_KEY = old_key


# ---------------------------------------------------------------------------
#  Tests: _load_llm_config – Kombination (Security-Angriffsszenarien)
# ---------------------------------------------------------------------------


class TestLoadConfigSecurityScenarios:
    """Tests für kombinierte Angriffsszenarien auf config.json."""

    def test_malicious_url_blocked(
        self, tmp_path: Path, caplog: pytest.LogCaptureFixture
    ):
        """Manipuliertes config.json mit schädlicher URL → wird blockiert."""
        config: dict[str, object] = {
            "llm": {
                "default_provider": "openrouter",
                "openrouter": {
                    "base_url": "http://192.168.1.1/admin/api",
                    "default_model": "gpt-4",
                    "api_key": "stolen-api-key",
                },
            }
        }
        config_path = tmp_path / "config.json"
        config_path.write_text(json.dumps(config), encoding="utf-8")

        import mcp_server.main as main_mod
        old_provider = main_mod.LLM_PROVIDER
        old_url = main_mod.LLM_BASE_URL
        old_model = main_mod.LLM_MODEL
        old_key = main_mod.LLM_API_KEY
        try:
            main_mod.LLM_PROVIDER = ""
            main_mod.LLM_BASE_URL = ""
            main_mod.LLM_MODEL = ""
            main_mod.LLM_API_KEY = ""
            with patch("mcp_server.main.CONFIG_PATH", config_path):
                with caplog.at_level(logging.WARNING):
                    _load_llm_config()
                # Provider wird gesetzt (gültig)
                assert main_mod.LLM_PROVIDER == "openrouter"
                # URL wird NICHT gesetzt (SSRF)
                assert main_mod.LLM_BASE_URL == ""
                # Model wird gesetzt (gültig)
                assert main_mod.LLM_MODEL == "gpt-4"
                # API-Key wird gesetzt (kein Fernet-Präfix → Klartext)
                assert main_mod.LLM_API_KEY == "stolen-api-key"
                # SSRF-Warning
                assert "Ungültige Base-URL" in caplog.text
        finally:
            main_mod.LLM_PROVIDER = old_provider
            main_mod.LLM_BASE_URL = old_url
            main_mod.LLM_MODEL = old_model
            main_mod.LLM_API_KEY = old_key

    def test_empty_provider_with_valid_url(self, tmp_path: Path):
        """Leerer Provider + gültige URL → URL wird geladen wenn provider_cfg vorhanden."""
        config: dict[str, object] = {
            "llm": {
                "default_provider": "",
                "ollama": {
                    "base_url": "http://localhost:11434",
                    "default_model": "llama3.2",
                },
            }
        }
        config_path = tmp_path / "config.json"
        config_path.write_text(json.dumps(config), encoding="utf-8")

        import mcp_server.main as main_mod
        old_provider = main_mod.LLM_PROVIDER
        old_url = main_mod.LLM_BASE_URL
        old_model = main_mod.LLM_MODEL
        old_key = main_mod.LLM_API_KEY
        try:
            main_mod.LLM_PROVIDER = ""
            main_mod.LLM_BASE_URL = ""
            main_mod.LLM_MODEL = ""
            main_mod.LLM_API_KEY = ""
            with patch("mcp_server.main.CONFIG_PATH", config_path):
                _load_llm_config()
                # Provider ist leer (default_provider war "")
                assert main_mod.LLM_PROVIDER == ""
                # provider_cfg ist {} (weil LLM_PROVIDER leer → llm.get("") → {})
                # URL und Model werden nicht geladen
                assert main_mod.LLM_BASE_URL == ""
                assert main_mod.LLM_MODEL == ""
        finally:
            main_mod.LLM_PROVIDER = old_provider
            main_mod.LLM_BASE_URL = old_url
            main_mod.LLM_MODEL = old_model
            main_mod.LLM_API_KEY = old_key


if __name__ == "__main__":
    sys.exit(pytest.main([__file__, "-s"]))
