# Wirtschaftlichkeitsanalyse: Token-Kompression (AKTUALISIERT)

**Status:** 🔄 Aktualisiert mit echtem Benchmark (tiktoken, cl100k_base / o200k_base)

## 1. Benchmark-Ergebnisse (ECHT)

| Metrik | Komprimiert | Expandiert | Differenz |
|--------|-------------|------------|-----------|
| **Zeichen** | 20.837 | 22.624 | -1.787 (7.9%) |
| **Tokens (cl100k)** | 7.433 | 7.251 | **+182 (+2.5%)** |
| **Tokens (o200k)** | 7.010 | 6.651 | **+359 (+5.4%)** |

**⚠️ KRITISCH: Die Kompression spart KEINE Tokens – sie kostet sogar mehr!**

## 2. Ursache: Tokenizer-Verhalten

| Canonical | Wort | Tokens (Wort) | Tokens (C) | Verhältnis |
|-----------|------|---------------|------------|------------|
| `*-SE1` | security | 1 | 3 | **3.00x** ❌ |
| `*-NE` | neustart | 3 | 2 | 0.67x ✅ |
| `*-TE` | tempfile | 2 | 2 | 1.00x ⚠️ |
| `*-BU` | bugfixes | 3 | 2 | 0.67x ✅ |
| `*-CA` | canonicals | 2 | 2 | 1.00x ⚠️ |
| `*-AK` | aktualisiert | 3 | 2 | 0.67x ✅ |
| `*-PR` | probleme | 3 | 2 | 0.67x ✅ |
| `*-EN` | entfernt | 3 | 2 | 0.67x ✅ |
| `*-GE` | generiert | 2 | 2 | 1.00x ⚠️ |
| `*-WI` | wirtschaftlich | 3 | 2 | 0.67x ✅ |

**Problem:** Der Tokenizer zerlegt `*-` oft in separate Tokens: `*` + `-` + Wort.

## 3. Veraltete Annahmen (BESTÄTIGT FALSCH)

| Annahme | Realität |
|---------|----------|
| 1 Zeichen = 1 Token | ❌ Falsch: 2.8-3.4 Zeichen/Token |
| `*-XX` spart Tokens | ❌ Falsch: spart nur Zeichen, nicht Tokens |
| 6.4% Ersparnis | ❌ Falsch: **-2.5% bis -5.4% Verlust** |
| Break-even ab 1. Lesen | ❌ Falsch: Es gibt keinen Break-even |

## 4. Rechnerische Verluste

```
Szenario: 5 Lesen/Tag
Verlust:  ~750 Tokens/Tag (bei cl100k)
Kosten:   ~$0.00003/Tag (bei OpenRouter)
```

Der monetäre Verlust ist vernachlässigbar, aber der **Token-Verlust** ist real.

## 5. Wirtschaftliche Bewertung

| Faktor | Bewertung |
|--------|-----------|
| **Token-Einsparnis** | ❌ Negativ (-2.5% bis -5.4%) |
| **Kosten-Ersparnis** | ⚠️ Vernachlässigbar (wenige Cent) |
| **Komplexität** | ❌ Erhöht (Latenz durch Expansion) |
| **Modell-Vergesslichkeit** | ✅ Positiv (weniger Kontext) |
| **Time-to-First-Token** | ⚠️ Kompensiert durch Expansion |

## 6. Fazit

**Die aktuelle Token-Kompression ist wirtschaftlich sinnlos.**

- ❌ Sie spart keine Tokens (sondern verschwendet mehr)
- ❌ Sie erhöht die Komplexität
- ⚠️ Der monetäre Verlust ist vernachlässigbar
- ✅ Sie kann als Konzept weiterentwickelt werden

## 7. Empfehlungen

### Kurzfristig
1. **Aktuelle Canonicals überprüfen:** Nur `*-NE`, `*-BU`, `*-AK`, `*-PR`, `*-EN`, `*-WI` sparen Token (0.67x)
2. **Problematische Canonicals reparieren:** `*-SE1` (security) kostet 3x so viele Tokens
3. **Alternative Ansätze:** Bessere Tokenizer-instabile Begriffe vermeiden

### Mittelfristig
1. **Token-optimiertes Format:** Statt `*-XX` (4+ Tokens) → `XX` (2 Tokens) für die häufigsten Begriffe
2. **Kontextfenster-optimierung:** Nicht Token-Zahl senken, sondern Kontext-Drift verhindern
3. **Statistisches Benchmarking:** Einzelne Tests für alle 205 Canonicals durchführen

### Langfristig
1. **Echte Token-Kompression:** Nur Begriffe komprimieren, die nachweislich Token sparen (0.50x oder besser)
2. **Alle Begriffe mit echtem Tokenizer testen** bevor sie in mappings.json aufgenommen werden
3. **Begriffe mit >1 Token für `<` 4 Zeichen entfernen** (nur wenn sie sparen)

---

*Erstellt am 13.06.2026, aktualisiert mit echtem Benchmark (tiktoken)*
