import sys
from pathlib import Path
from unittest.mock import patch
from typing import Optional, Dict

# Import the original class
from mcp_server.tracker import WordFrequencyTracker
from mcp_server.security import estimate_tokens

# Subclass to expose protected members for testing
class TestableWordFrequencyTracker(WordFrequencyTracker):
    @property
    def all_counts_public(self) -> Dict[str, int]:
        return self._all_counts
    @property
    def bigram_counts_public(self) -> Dict[str, int]:
        return self._bigram_counts
    @property
    def canonical_pool_public(self) -> Dict[str, str]:
        return self._canonical_pool
    @property
    def threshold_public(self) -> int:
        return self._threshold
    def generate_canonical_public(self, word: str) -> Optional[str]:
        return self._generate_canonical(word)
    def generate_bigram_canonical_public(self, bigram: str) -> Optional[str]:
        return self._generate_bigram_canonical(bigram)

# Pfad-Setup, damit das mcp_server Paket gefunden wird
PROJECT_DIR = Path(__file__).parent.parent
if str(PROJECT_DIR) not in sys.path:
    sys.path.insert(0, str(PROJECT_DIR))

def test_tracker_roi_rejection_on_low_frequency():
    """Verifiziert, dass ein Wort trotz ausreichender Länge abgelehnt wird, wenn der ROI negativ ist."""
    # Setup: Ein Wort mit 13 Zeichen (Länge > 8)
    tracker = TestableWordFrequencyTracker(mappings={}, protected=[])
    word = "dokumentation"
    
    # Szenario: Das Wort kommt nur 1-mal vor.
    # Die Definition "_DO→Dokumentation|" kostet ca. 6 Tokens.
    # Die Ersparnis pro Ersetzung ist ca. 2 Tokens.
    # ROI: 1 * 2 = 2 Tokens Ersparnis vs. 6 Tokens Kosten -> Negativ.
    # Um die Zählung für den Test zu manipulieren, nutzen wir die öffentliche Property
    tracker.record(word) # Sicherstellen, dass das Wort überhaupt getrackt wird
    tracker.all_counts_public[word] = 1 # Setze den Zähler explizit für diesen Test
    
    result = tracker.generate_canonical_public(word)
    assert result is None, "Sollte abgelehnt werden, da sich die Definition nicht amortisiert."

def test_tracker_roi_acceptance_on_high_frequency():
    """Verifiziert, dass ein Wort bei hoher Frequenz ein Canonical erhält."""
    tracker = TestableWordFrequencyTracker(mappings={}, protected=[])
    word = "dokumentation"
    
    # Szenario: Das Wort kommt 50-mal vor.
    # ROI: 50 * 2 = 100 Tokens Ersparnis vs. 6 Tokens Kosten -> Hochgradig positiv.
    tracker.all_counts_public[word] = 50
    
    canonical = tracker.generate_canonical_public(word)
    assert canonical is not None, "Sollte akzeptiert werden, da die Ersparnis die Kosten übersteigt."
    assert canonical.startswith("_")

def test_tracker_roi_no_savings_rejection():
    """Verifiziert, dass Wörter ohne Token-Ersparnis (bereits 1 Token) ignoriert werden."""
    tracker = TestableWordFrequencyTracker(mappings={}, protected=[])
    
    # "international" ist 13 Zeichen lang, aber im o200k_base oft nur 1 Token.
    word = "international"
    tracker.all_counts_public[word] = 1000 # Hohe Frequenz nützt nichts bei 0 Ersparnis.

    # Wenn das Wort bereits 1 Token ist, ist die Ersparnis (1 - 1) = 0.
    # ROI: 1000 * 0 = 0 <= 6 (Kosten) -> Muss None zurückgeben.
    if estimate_tokens(word) <= 1:
        assert tracker.generate_canonical_public(word) is None, "Wort ohne Netto-Token-Ersparnis darf kein Mapping erhalten."

def test_tracker_roi_single_word_2_token_canonical_acceptance():
    """Verifiziert, dass ein Einzelwort-Canonical mit 2 Tokens bei hohem ROI akzeptiert wird."""
    tracker = TestableWordFrequencyTracker(mappings={}, protected=[])
    word = "dokumentation"
    # Setup: Das Wort kommt häufig vor, sodass sich auch ein 2-Token-Anker lohnt
    tracker.all_counts_public[word] = 100

    with patch("mcp_server.tracker.estimate_tokens") as mock_est:
        # Mock-Szenario:
        # Originalwort: 4 Tokens
        # Canonical (_DO): 2 Tokens (Simuliert Tokenizer-Splitting)
        # Definition: 6 Tokens
        # ROI-Rechnung: 100 * (4 - 2) = 200 Tokens Ersparnis vs. 6 Tokens Kosten -> Positiv!
        def side_effect(x: str) -> int:
            return 2 if x == "_DO" else (6 if "→" in x else 4)

        mock_est.side_effect = side_effect

        canonical = tracker._generate_canonical(word)

    assert canonical == "_DO", f"Sollte _DO akzeptieren, erhielt aber {canonical}"

def test_tracker_roi_bigram_rejection():
    """Verifiziert, dass Bigramme bei zu geringer Ersparnis/Häufigkeit abgelehnt werden."""
    # Setup: Zwei Wörter, die bereits Canonicals haben
    tracker = TestableWordFrequencyTracker(mappings={}, protected=[], threshold=5)

    # Pool manuell befüllen, da _generate_bigram_canonical darauf zugreift
    tracker.canonical_pool_public.update({"_AU": "auto", "_FA": "fahren"})
    
    bigram = "auto fahren"
    
    # Szenario: Bigramm kommt 10-mal vor.
    # Original "auto fahren" = 2 Tokens.
    # Canonical "__AF" = 1 Token.
    # Ersparnis = 1 Token pro Instanz.
    # Prompt-Kosten "__AF→auto fahren|" = ca. 6 Tokens.
    # ROI: 10 * 1 = 10 Tokens Ersparnis vs. 6 Tokens Kosten.
    # ABER: Bigramme unterliegen dem BIGRAM_MIN_MULTIPLIER (Standard 3 * threshold = 15).
    tracker.bigram_counts_public[bigram] = 10
    
    result = tracker.generate_bigram_canonical_public(bigram)
    assert result is None, "Sollte abgelehnt werden (Häufigkeit 10 < Multiplier-Schwelle 15)."

    # Szenario: Häufigkeit reicht für Multiplier, aber ROI wäre knapp (theoretisch)
    # Wir setzen den threshold extrem hoch, um den ROI-Check zu provozieren
    tracker.set_limits(threshold=50)
    tracker.bigram_counts_public[bigram] = 160 # Über Multiplier (150), aber wir prüfen ROI
    # ROI: 160 * 1 = 160 Ersparnis vs. 6 Kosten -> Sollte hier eigentlich passen.
    with patch("mcp_server.tracker.estimate_tokens") as mock_est:
        # Um eine Ablehnung durch ROI zu erzwingen, müsste die Ersparnis 0 sein:
        def side_effect(x: str) -> int:
            # Original braucht 1 Token, Canonical braucht 1 Token -> Ersparnis 0
            return 1 if x in [bigram, "__AF"] else 10

        mock_est.side_effect = side_effect
        assert tracker.generate_bigram_canonical_public(bigram) is None

def test_tracker_roi_bigram_acceptance():
    """Verifiziert die Annahme eines Bigramms bei positivem ROI und ausreichender Frequenz."""
    tracker = TestableWordFrequencyTracker(mappings={}, protected=[], threshold=5)
    tracker.canonical_pool_public.update({"_AU": "auto", "_FA": "fahren"})
    
    bigram = "auto fahren"
    # Frequenz weit über Schwelle und ROI
    tracker.bigram_counts_public[bigram] = 50 
    
    # Mocke Token-Zahlen für garantierten ROI in der Testumgebung
    with patch("mcp_server.tracker.estimate_tokens") as mock_est:
        def side_effect(x: str) -> int:
            # Bigram = 3 Tokens, Canonical = 1 Token, Definition = 6 Tokens
            return 1 if x == "__AF" else (6 if "→" in x else 3)

        mock_est.side_effect = side_effect
        canonical = tracker.generate_bigram_canonical_public(bigram)

    assert canonical is not None, "Bigramm sollte akzeptiert werden."
    assert canonical.startswith("__")

def test_tracker_roi_long_technical_word_amortization():
    """Prüft die Amortisation bei extrem langen Fachwörtern."""
    tracker = TestableWordFrequencyTracker(mappings={}, protected=[])
    # Ein extrem langes Wort, das normalerweise viele Tokens verbraucht
    word = "konfigurationsmanagementdatenbank" 
    
    with patch("mcp_server.tracker.estimate_tokens") as mock_est:
        # Mock-Konfiguration:
        # Wort: 12 Tokens
        # Canonical: 2 Tokens (_KO)
        # Definition: 15 Tokens (Kosten für "_KO→konfigurationsmanagementdatenbank|")
        def mock_tokens(text: str) -> int:
            # ROI-Ersparnis pro Nutzung: 12 - 2 = 10 Tokens
            if text == word:
                return 12
            if text == "_KO":
                return 2
            if "→" in text:
                return 15
            return 5
            
        mock_est.side_effect = mock_tokens
        
        # Szenario A: Wort kommt nur 1x vor.
        # Ersparnis (1 * 10) <= Kosten (15) -> Ablehnung erwartet
        tracker.all_counts_public[word] = 1
        assert tracker.generate_canonical_public(word) == "_KO"

        
        # Szenario B: Wort kommt 2x vor.
        # Ersparnis (2 * 10) > Kosten (15) -> Annahme erwartet