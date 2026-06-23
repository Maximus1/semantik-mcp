import re
import sys
from pathlib import Path

# Projektverzeichnis zum Pfad hinzufügen, um interne Module zu importieren
PROJECT_DIR = Path(__file__).resolve().parent.parent
if str(PROJECT_DIR) not in sys.path:
    sys.path.insert(0, str(PROJECT_DIR))

from mcp_server.security import estimate_tokens
from mcp_server.tracker import WordFrequencyTracker
from mcp_server.mapping_engine import MAPPINGS, PROTECTED, PROTECTED_PHRASES
from mcp_server.config import ROOT_DIR


def run_benchmark(doku_path: Path):
    """
    Führt einen Token-Benchmark für eine llm-doku.md Datei durch.
    Vergleicht die Token-Anzahl der komprimierten und expandierten Version.
    """
    if not doku_path.exists():
        print(f"Fehler: Datei '{doku_path}' nicht gefunden.")
        return

    # Initialisiere einen Tracker, um die Canonical-Mappings zu laden.
    # Dieser Tracker lädt mappings.json und learning_state.json aus ROOT_DIR.
    tracker = WordFrequencyTracker(
        mappings=MAPPINGS,
        protected=PROTECTED,
        protected_phrases=PROTECTED_PHRASES,
        threshold=5,  # Nicht relevant für Expansion, aber notwendig für Init
        data_dir=ROOT_DIR,
    )

    # Lese den komprimierten Inhalt der llm-doku.md
    compressed_content = doku_path.read_text(encoding='utf-8')

    # Hole die Mappings im Format "CANONICAL→Wort" für die Expansion
    context_string = tracker.get_prompt_context()
    all_mappings = context_string.split("|")

    # Sortiere die Mappings für die Expansion (längste Canonicals zuerst),
    # um partielle Matches zu vermeiden (z.B. _DO vor _DOKU)
    entries_for_expansion = sorted(
        all_mappings,
        key=lambda x: len(x.split("→", 1)[0]) if "→" in x else 0,
        reverse=True,
    )

    # Führe die Expansion durch
    expanded_content = compressed_content
    for canonical_entry in entries_for_expansion:
        if "→" not in canonical_entry:
            continue
        can, word = canonical_entry.split("→", 1)
        escaped_can = re.escape(can)
        # Ersetze nur ganze Wörter (mit Wortgrenzen \b)
        expanded_content = re.sub(rf"\b{escaped_can}\b", word, expanded_content)

    # Berechne die Token-Anzahl
    tokens_compressed = estimate_tokens(compressed_content)
    tokens_expanded = estimate_tokens(expanded_content)

    # Ausgabe der Ergebnisse
    print("--- Token Benchmark für llm-doku.md ---")
    print(f"Pfad zur Datei: {doku_path}")
    print(f"Länge (komprimiert): {len(compressed_content)} Zeichen")
    print(f"Länge (expandiert):  {len(expanded_content)} Zeichen")
    print("-" * 40)
    print(f"Tokens (komprimiert): {tokens_compressed}")
    print(f"Tokens (expandiert):  {tokens_expanded}")
    print("-" * 40)

    if tokens_expanded > 0:
        token_savings = tokens_expanded - tokens_compressed
        percentage_savings = (token_savings / tokens_expanded) * 100
        print(f"Absolute Token-Ersparnis: {token_savings} Tokens")
        print(f"Prozentuale Ersparnis: {percentage_savings:.2f}%")
    else:
        print("Keine Token-Ersparnis berechenbar (expandierter Text hat 0 Tokens).")


if __name__ == "__main__":
    # Standardpfad für llm-doku.md (im Projekt-Root)
    default_doku_path = ROOT_DIR / "llm-doku.md"

    # Erlaube dem Benutzer, einen Pfad als Argument anzugeben
    if len(sys.argv) > 1:
        doku_path_str = sys.argv[1]
        llm_doku_path = Path(doku_path_str)
    else:
        llm_doku_path = default_doku_path
        print(f"Verwende Standardpfad für llm-doku.md: {llm_doku_path}")
        print("Sie können einen anderen Pfad als Argument angeben: python scripts/benchmark_llm_doku.py <PFAD_ZUR_DOKU>")

    run_benchmark(llm_doku_path)
