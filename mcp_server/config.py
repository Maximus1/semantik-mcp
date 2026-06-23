"""
Zentrale Konfiguration für den Semantik MCP Server.

Stellt den ROOT_DIR und den einheitlichen CONFIG_PATH bereit,
um Inkonsistenzen zwischen main.py und llm_providers.py zu vermeiden.
"""

from pathlib import Path

ROOT_DIR = Path(__file__).resolve().parent.parent
CONFIG_PATH = ROOT_DIR / "config.json"
