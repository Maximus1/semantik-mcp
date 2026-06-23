"""
Benchmark: Token-Einsparnis mit echtem Tokenizer (tiktoken)

Misst die reale Token-Anzahl für komprimierte vs. expandierte LLM-Doku.
Vergleicht cl100k_base (OpenAI) und andere Tokenizer.
"""

import json
from typing import cast
import tiktoken
from pathlib import Path


def count_tokens(text: str, encoding_name: str) -> int:
    """Zählt Tokens mit dem angegebenen Encoding."""
    try:
        enc = tiktoken.get_encoding(encoding_name)
    except Exception:
        enc = tiktoken.get_encoding("cl100k_base")
    return len(enc.encode(text))


def main():
    # LLM-Doku laden
    doku_path = Path("g:/Programmierung/semantik MCP/llm-doku.md")
    if not doku_path.exists():
        print(f"FEHLER: {doku_path} nicht gefunden")
        return

    compressed = doku_path.read_text(encoding="utf-8")

    # Expandierte Version laden (über Semantic MCP)
    # Wir simulieren die Expansion manuell
    mappings_path = Path("g:/Programmierung/semantik MCP/mappings.json")
    if mappings_path.exists():
        mappings: dict[str, str | list[str]] = cast(
            dict[str, str | list[str]],
            json.loads(mappings_path.read_text(encoding="utf-8"))
        )
    else:
        mappings: dict[str, str | list[str]] = {}

    expanded = compressed
    for canonical, variants in mappings.items():
        if canonical.startswith(("*-", "**-")) and variants:
            word: str = variants[0] if isinstance(variants, list) and variants else str(variants)
            expanded = expanded.replace(canonical, word)

    print("=" * 60)
    print("BENCHMARK: Token-Einsparnis mit echtem Tokenizer")
    print("=" * 60)
    print()

    # Tokenizer vergleichen
    encodings = ["cl100k_base", "o200k_base"]  # OpenAI Tokenizer
    
    for enc_name in encodings:
        try:
            enc = tiktoken.get_encoding(enc_name)
        except Exception:
            print(f"Tokenizer '{enc_name}' nicht verfügbar, überspringe...")
            continue

        tokens_compressed = len(enc.encode(compressed))
        tokens_expanded = len(enc.encode(expanded))
        savings = tokens_expanded - tokens_compressed
        savings_pct = (savings / tokens_expanded * 100) if tokens_expanded > 0 else 0

        chars_compressed = len(compressed)
        chars_expanded = len(expanded)
        chars_ratio = chars_compressed / chars_expanded if chars_expanded > 0 else 0

        print(f"Tokenizer: {enc_name}")
        print(f"  Zeichen: {chars_compressed:,} (komprimiert) vs. {chars_expanded:,} (expandiert)")
        print(f"  Tokens:  {tokens_compressed:,} (komprimiert) vs. {tokens_expanded:,} (expandiert)")
        print(f"  Ersparnis: {savings:,} Tokens ({savings_pct:.1f}%)")
        print(f"  Zeichen/Token: {chars_compressed/tokens_compressed:.1f} (komprimiert) vs. {chars_expanded/tokens_expanded:.1f} (expandiert)")
        print(f"  Kompression (Zeichen): {(1-chars_ratio)*100:.1f}%")
        print()

    # Einzelne Canonicals testen
    print("=" * 60)
    print("TEST: Token-Verbrauch einzelner Canonicals")
    print("=" * 60)
    print()

    test_cases = [
        ("*-SE1", "security"),
        ("*-NE", "neustart"),
        ("*-TE", "tempfile"),
        ("*-BU", "bugfixes"),
        ("*-CA", "canonicals"),
        ("*-AK", "aktualisiert"),
        ("*-PR", "probleme"),
        ("*-EN", "entfernt"),
        ("*-GE", "generiert"),
        ("*-WI", "wirtschaftlich"),
    ]

    enc = tiktoken.get_encoding("cl100k_base")
    print(f"{'Canonical':<12} {'Wort':<20} {'Tokens (Wort)':<15} {'Tokens (C)':<15} {'Verhältnis':<10}")
    print("-" * 72)

    for canonical, word in test_cases:
        tokens_word = len(enc.encode(word))
        tokens_canon = len(enc.encode(canonical))
        ratio = tokens_canon / tokens_word if tokens_word > 0 else 0
        status = "✅" if ratio < 1 else "⚠️"
        print(f"{canonical:<12} {word:<20} {tokens_word:<15} {tokens_canon:<15} {ratio:.2f} {status}")

    print()
    print("=" * 60)
    print("FAZIT")
    print("=" * 60)
    print()

    # Gesamtanalyse
    enc = tiktoken.get_encoding("cl100k_base")
    tokens_compressed = len(enc.encode(compressed))
    tokens_expanded = len(enc.encode(expanded))
    savings = tokens_expanded - tokens_compressed
    savings_pct = (savings / tokens_expanded * 100) if tokens_expanded > 0 else 0

    print(f"Reale Token-Einsparnis: {savings:,} Tokens ({savings_pct:.1f}%)")
    print()

    if savings_pct > 10:
        print("✅ Gut: Die Kompression ist effektiv.")
    elif savings_pct > 0:
        print("⚠️ Mittel: Die Kompression bringt eine moderate Einsparnis.")
    else:
        print("❌ Schlecht: Die Kompression spart keine Tokens oder verschlechtert sogar.")

    print()
    print("Empfehlung: Nur wenn >10% Token-Einsparnis lohnt sich der Aufwand.")
    print()


if __name__ == "__main__":
    main()
