"""
Tests für die Spracherkennung (detect_language) des Semantik MCP Servers.

Abdeckung:
- Lateinische Sprachen (de, en, fr, es, it, pt, nl)
- Nicht-Lateinische Skripte (ru, ar, he, el, ja, zh, ko)
- Gemischte Sprachen
- Kurze Texte und Edge-Cases (leer, Zahlen, unbekannt)
"""

import pytest
import sys
from pathlib import Path

PROJECT_DIR = Path(__file__).parent.parent
if str(PROJECT_DIR) not in sys.path:
    sys.path.insert(0, str(PROJECT_DIR))

from mcp_server.mapping_engine import detect_language


class TestDetectLanguageLatin:
    """Tests für lateinische Sprachen."""

    # Deutsch
    def test_german_basic(self):
        print("\n[Language] Teste Deutsch (Standard)")
        assert detect_language("Der Hund und die Katze sind auf dem Grundstück.") == "de"

    def test_german_umlaut(self):
        print("[Language] Teste Deutsch (Umlaute)")
        assert detect_language("Größe, Ähnlichkeit und Übersetzung") == "de"

    def test_german_short_word(self):
        # „ß“ ist hochspezifisch für Deutsch
        assert detect_language("Straße") == "de"

    # Englisch
    def test_english_basic(self):
        print("[Language] Teste Englisch")
        assert detect_language("The quick brown fox jumps over the lazy dog.") == "en"

    def test_english_short_no_stopwords(self):
        assert detect_language("Hello world") == "unknown"

    # Französisch
    def test_french_basic(self):
        assert detect_language("Le chat et la souris sont dans le jardin.") == "fr"

    def test_french_chars(self):
        assert detect_language("Le café est très bon.") == "fr"

    # Spanisch
    def test_spanish_basic(self):
        assert detect_language("El niño y la niña están en el café.") == "es"

    def test_spanish_specific_char(self):
        assert detect_language("Señor") == "es"

    # Italienisch
    def test_italian_basic(self):
        assert detect_language("Il gatto e il cane sono in casa.") == "it"

    # Portugiesisch
    def test_portuguese_basic(self):
        assert detect_language("O cão e o gato estão na casa.") == "pt"

    # Niederländisch
    def test_dutch_basic(self):
        assert detect_language("De hond en de kat zijn in het huis.") == "nl"

    def test_dutch_digraph_ij(self):
        assert detect_language("Ijsselmeer") == "nl"


class TestDetectLanguageMixed:
    """Tests für gemischte Sprachen."""

    def test_mixed_german_english(self):
        text = "Der Hund and the dog sind here."
        print(f"\n[Language] Teste Mischsprache: '{text}'")
        assert detect_language(text) == "mixed"

    def test_mixed_french_spanish(self):
        text = "Le chat et el gato son amigos."
        assert detect_language(text) == "mixed"

    def test_not_mixed_clear_winner(self):
        text = "Das Haus ist groß und sehr schön."
        print("[Language] Teste eindeutigen Gewinner trotz kurzer Sätze")
        assert detect_language(text) == "de"


class TestDetectLanguageNonLatin:
    """Tests für nicht-lateinische Schriften."""

    def test_cyrillic_russian(self):
        print("\n[Script] Teste Kyrillisch (Russisch)")
        assert detect_language("Привет мир") == "ru"

    def test_japanese_hiragana(self):

        assert detect_language("こんにちは世界") == "ja"

    def test_chinese(self):
        print("[Script] Teste Japanisch (Hiragana)")
        assert detect_language("你好世界") == "zh"

    def test_korean(self):
        assert detect_language("안녕하세요 세계") == "ko"

    def test_arabic(self):
        print("[Script] Teste Arabisch")
        assert detect_language("مرحبا بالعالم") == "ar"

    def test_greek(self):
        assert detect_language("Γειά σου Κόσμε") == "el"

    def test_hebrew(self):
        assert detect_language("שלום עולם") == "he"


class TestDetectLanguageEdgeCases:
    """Tests für Edge-Cases."""

    def test_empty_string(self):
        print("\n[Edge-Case] Teste leerer String")
        assert detect_language("") == "unknown"

    def test_whitespace_only(self):
        assert detect_language("   \n\t  ") == "unknown"

    def test_numbers_only(self):
        print("[Edge-Case] Teste nur Zahlen")
        assert detect_language("123 456 789") == "unknown"

    def test_single_unknown_word(self):
        assert detect_language("Hallo") == "unknown"

    def test_single_char_latin(self):
        assert detect_language("X") == "unknown"

    def test_emoji_and_symbols(self):
        assert detect_language("🎉🚀💻") == "unknown"

    def test_very_short_with_diacritic(self):
        # „für" ist ein deutsches Stoppwort
        assert detect_language("für") == "de"

if __name__ == "__main__":
    sys.exit(pytest.main([__file__, "-s"]))
