"""
Skript zur Bereinigung der mappings.json.

Entfernt alle auto-generierten Canonicals (_XX oder __XX), die keine
reale Token-Ersparnis im o200k_base (GPT-4o) Tokenizer bringen.
Manuelle Mappings bleiben erhalten.
"""

import json
import sys
from pathlib import Path

# Projektverzeichnis zum Pfad hinzufügen für interne Imports
PROJECT_ROOT = Path(__file__).resolve().parent.parent
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from mcp_server.security import estimate_tokens, atomic_write_json
from mcp_server.config import ROOT_DIR

def cleanup_mappings() -> None:
    mappings_path = ROOT_DIR / "mappings.json"
    
    if not mappings_path.exists():
        print(f"Fehler: {mappings_path} nicht gefunden.")
        return

    try:
        with open(mappings_path, "r", encoding="utf-8") as f:
            mappings: dict[str, list[str]] = json.load(f)
    except json.JSONDecodeError as exc:
        print(f"Fehler beim Laden der JSON: {exc}")
        return

    original_count = len(mappings)
    cleaned_mappings: dict[str, list[str]] = {}
    removed_count = 0
    saved_potential = 0
    changed = False

    print(f"Analysiere {original_count} Mappings auf Token-Effizienz...\n")

    for canonical, variants in mappings.items():
        # 1. Dubletten innerhalb der Varianten-Liste entfernen (case-insensitive)
        if variants:
            unique_variants: list[str] = []
            seen: set[str] = set()
            for v in variants:
                v_low = v.strip().lower()
                if v_low not in seen:
                    unique_variants.append(v)
                    seen.add(v_low)
            
            if len(unique_variants) < len(variants):
                print(f"[*] Dubletten bereinigt in '{canonical}': {len(variants)} -> {len(unique_variants)}")
                variants = unique_variants
                changed = True

        # Manuelle Mappings behalten (erkennbar am fehlenden Unterstrich-Präfix)
        if not canonical.startswith("_"):
            cleaned_mappings[canonical] = variants
            continue
        if not variants:
            removed_count += 1
            continue

        # Wir prüfen das erste Wort der Varianten (das Original)
        original_word = variants[0]
        tokens_orig = estimate_tokens(original_word)
        tokens_can = estimate_tokens(canonical)

        # Nur behalten, wenn es wirklich Platz spart
        if tokens_orig > tokens_can:
            cleaned_mappings[canonical] = variants
            saved_potential += (tokens_orig - tokens_can)
        else:
            print(f"[-] Entferne: '{canonical}' <- '{original_word}' (Spart 0 Tokens)")
            removed_count += 1
            changed = True

    # Alphabetische Sortierung der Mappings nach dem Canonical-Key
    sorted_mappings = dict(sorted(cleaned_mappings.items()))
    
    # Prüfen, ob sich der Inhalt oder die Reihenfolge geändert hat
    if mappings != sorted_mappings or list(mappings.keys()) != list(sorted_mappings.keys()):
        changed = True

    if changed:
        atomic_write_json(mappings_path, sorted_mappings)
        print("\nBereinigung abgeschlossen.")
        if removed_count > 0:
            print(f"Entfernt: {removed_count} ineffiziente Einträge.")
        print(f"Verbleibend: {len(sorted_mappings)} effektive Mappings (alphabetisch sortiert).")
    else:
        print("\nKeine ineffizienten Mappings gefunden. Alles optimal!")

if __name__ == "__main__":
    cleanup_mappings()
