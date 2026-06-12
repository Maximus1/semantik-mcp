# Semantik MCP Server – Durchgeführte Fixes (12.06.2026)

## Zusammenfassung

Es wurden **7 kritische/höchstprioritäre Bugs** im Semantik MCP Server behoben.
Alle **209 bestehenden Tests** laufen weiterhin fehlerfrei.

---

## Durchgeführte Fixes

### P1: Ciphertext-als-API-Key Sicherheitslücke (`llm_providers.py` + `main.py`)
**Problem 1:** Bei fehlgeschlagener Fernet-Entschlüsselung wurde der Roh-Ciphertext als API-Key an den LLM-Provider gesendet.

**Problem 2:** `_load_llm_config()` setze `LLM_API_KEY` auf `None` (statt `""`) wenn `secrets.decrypt()` fehlschlug. Der laufende Server-Instanz hatte den alten Code noch aktiv.

**Fix:**
- `decrypt()` gibt jetzt `None` zurück bei Entschlüsselungsfehlern (statt Leerstring)
- Fernet-Ciphertexts werden anhand des `gAAAAA`-Prefix erkannt
- Nicht-Fernet-Werte werden als Klartext zurückgegeben (für unverschlüsselte Configs)
- `get_provider()` bei Decryption-Fehler: `api_key` bleibt `None`, kein Fallback auf Ciphertext
- **`_load_llm_config()` (NEU):** `decrypted if decrypted else ""` verhindert `None`-Leak in `LLM_API_KEY`
- Server MUSS nach Deployment neugestartet werden, damit der Fix greift
- 2 Tests angepasst, 1 neuer Test hinzugefügt

---

### P2: `str.replace` ohne Wortgrenzen in `tool_expand_doku` (`main.py`)
**Problem:** Canonicals wurden mit `str.replace` ersetzt, was zu Teilstring-Expansion führte (z.B. `*-DO` in "Dokument" → "Dokumentationkument").

**Fix:**
- `str.replace` durch `re.sub(re.escape(can), word, ...)` ersetzt
- Verhindert partielle Expansion von Substrings

---

### P3: Defekte URL-Validierungs-Regex (`security.py`)
**Problem:** `[A-Za-z0-9:/._-]+` erlaubte keine Query-Parameter (`?`), Fragmente (`#`), URL-Encoding (`%`).

**Fix:**
- Regex erweitert um: `?`, `%`, `#`, `@`, `!`, `$`, `&`, `'`, `(`, `)`, `*`, `+`, `,`, `;`, `=`, `[`, `]`, `~`
- Valide URLs mit Query-Parametern werden jetzt korrekt akzeptiert

---

### P4: Global Mutable State ohne Thread-Safety (`mapping_engine.py`)
**Problem:** `REVERSE`, `PROTECTED_LOWER`, `PROTECTED_RE`, `_ENTITY_PATTERNS` waren globale mutable Datenstrukturen ohne Lock.

**Fix:**
- `threading.RLock` (`_MAPPING_LOCK`) eingeführt
- `_refresh_global_mappings()`: Erstelle neue Strukturen, dann atomar zuweisen
- `_normalize_term()`, `map_text()`, `summarize_text()`, `extract_entities()`: Lock-basierte Snapshots
- **Keine Haltbedingungen** – alle Leser verwenden lokale Snapshots

---

### P5: Resolve-vor-Validate-Lücke in `tool_config_llm_doku` (`main.py`)
**Problem:** `Path(path).resolve()` wurde **vor** `_resolve_and_validate_path()` aufgerufen – Symlinks wurden vor der Validierung aufgelöst.

**Fix:**
- Erst den vollen Pfad bauen (`Path(path) / filename`), dann validieren
- `resolve()` mit Symlink-Schutz erfolgt ausschließlich in `_resolve_and_validate_path()`

---

### P11: Fehlende `flush_learning()`-Methode (`tracker.py`)
**Problem:** MCP-Tools (`tool_get_learning_stats`, `tool_save_llm_doku`) riefen `TRACKER.flush_learning()` auf – diese Methode existierte nicht.

**Fix:**
- `flush_learning()` zur `WordFrequencyTracker`-Klasse hinzugefügt
- Ruft `_persist_now()` auf (erzwingt sofortige Persistenz des Lern-Zustands)

---

### P13: Doppeltes `---`-Trennzeichen in `tool_save_llm_doku` (`main.py`)
**Problem:** Trennzeichen wurde sowohl außerhalb als auch innerhalb des FileLocks geschrieben → doppeltes `---`.

**Fix:**
- Content-Zusammensetzung (Header/`---`-Logik) in den Lock verlagert
- Größenprüfung erfolgt vor der Content-Erstellung
- Datei wird in einem einzigen `fh.write()`-Aufruf geschrieben

---

## Test-Status

| Modul | Tests | Status |
|-------|-------|--------|
| test_tracker.py | 54 | ✅ 54/54 |
| test_llm_providers.py | 27 | ✅ 27/27 |
| test_map_text.py | 13 | ✅ 13/13 |
| test_summarize_text.py | 16 | ✅ 16/16 |
| test_detect_language.py | 30 | ✅ 30/30 |
| test_security.py | 20 | ✅ 20/20 |
| test_ssrf_protection.py | 17 | ✅ 17/17 |
| test_optimize_code.py | 17 | ✅ 17/17 |
| test_run_server.py | 15 | ✅ 15/15 |
| **Gesamt** | **209** | **✅ 209/209** |

---

## Betroffene Dateien

| Datei | Änderung |
|-------|----------|
| `mcp_server/llm_providers.py` | `decrypt()`-Signatur geändert |
| `mcp_server/main.py` | `tool_expand_doku`, `tool_save_llm_doku`, `tool_config_llm_doku` gefixt |
| `mcp_server/security.py` | `validate_llm_url()` Regex erweitert |
| `mcp_server/mapping_engine.py` | Thread-Safety mit `_MAPPING_LOCK` |
| `mcp_server/tracker.py` | `flush_learning()`-Methode ergänzt |
| `tests/test_llm_providers.py` | 2 Tests angepasst, 1 neuer Test |