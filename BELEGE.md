# BELEGE — Fehler unmöglich machen (MacShell)

Auftrag 05.12.2026. Arbeitet auf Branch `MythosOfs/fehler-unmoeglich`.
Vorgehen: erst Hypothesen, dann je Klasse Beweis (rot auf altem Fehler, grün auf HEAD).
Befehlsprotokoll steht am Ende.

## Hypothesenliste

| # | Ansatz | Status | Beleg / Grund |
|---|--------|--------|---------------|
| H1 | Veralteter Config-Name in Anleitungen/Befehlen (`qs -c macbar`, `~/.config/quickshell/macbar/`), obwohl die Config `MacShell` heißt. Fix-Commit 926af85 übersetzte die Hilfetexte, ließ aber Kopfkommentare stehen. | gemessen | siehe unten, Klasse K1 |
| H2 | i18n-Drift: es/ru-Schlüsselmengen divergieren, doppelte JSON-Schlüssel, und der übersetzte Versionsschlüssel `"Version X.Y.Z …"` bleibt beim Release-Bump stehen. Fix-Commits c8f6287 (Duplikate/Schlüssel), 9c742a9 (Version 0.4.3→0.5.3, Sync). | gemessen | Klasse K2 |
| H3 | Bash-only `read -p` in generierten `sh -c`-Befehlen. e6ce4a1 reparierte MacBar + MacDock und testete sie; `MacInstaller/shell.qml` blieb stehen und ist ungetestet. | gemessen | Klasse K3 |
| H4 | Predictable `/tmp` für Zustands-/Cache-Dateien (brightness.sh, tone.sh, MacBar-Recorder, setwall, wallpause). 2c98962 reparierte das Ausführungs-Problem (sourcing) in greeter/gaming, aber nicht diese. | offen — nicht ausreichend getestet | Nur eine Fix-Runde (2c98962) mit Ausführungsrisiko belegt; die übrigen Fundstellen sind Datenfiles. Keine zweite unabhängige Fehlerklasse im Log gemessen, daher nicht als Check umgesetzt. |
| H5 | Property-Tests für eingabeabhängige Fix-Bugs: Genius-Parser/Cache-Key, `parseWifiStatus`/splitNm, `normalizeModeEntry`, CaptureGate-Sturm. | gemessen | Phase 2: Genius + normalizeModeEntry + CaptureGate als Property (rot auf alt), splitNm-Roundtrip gemessen |
| H6 | Kommentare, die Code wiederholen vs. echte Einschränkung. | gemessen | Phase 3 |

## Klasse K1 — Veralteter Config-Name in Anleitungen

Vorkommen (Fix 926af85 übersetzte ~23 Hilfetext-Zeilen über 5 Dateien; Reste heute):
- `MacShell/MacBar.qml:4` `qs -c macbar`
- `MacShell/MacDock.qml:4` `qs -c macbar`
- `MacShell/shell.qml:12,13,14,16` `~/.config/quickshell/macbar/` ×3 und `qs -c macbar`
- `MacShell/shell.qml:16` `qs -c macdock` (im „entferne deinen Autostart“-Satz)

Die echte Config heißt `MacShell` (install.sh:14,89,92). `macbar`/`macdock` sind nur noch Layer-Namespaces (bleiben korrekt).

Status: **gemessen.** Check `test_no_stale_config_name_in_shipped_sources` (tests/test_repo_invariants.py).
- Grün auf HEAD: `Ran 4 tests ... OK` (unittest-Ausgabe oben).
- Rot auf altem Stand: Worktree auf HEAD 423b1e5, Check kopiert → Ausgabe listet
  `MacShell/MacBar.qml:4: ... quickshell/macbar/ and run: qs -c macbar`,
  `MacShell/MacDock.qml:4`, `MacShell/shell.qml:12..15`, `FAILED (failures=1)`.


## Klasse K2 — i18n/Version-Drift

Vorkommen:
- c8f6287: doppelte Schlüssel (`No wallpapers match “`, `★ Favourites`) entfernt, 17 fehlende ru-Schlüssel ergänzt; fügte `"Version 0.4.2 …"` in ru ein.
- 9c742a9: „Sync drifted translations“, `"Version 0.4.3"` → `"Version 0.5.3"` in MacInstaller/lang (war über etliche Releases stale: VERSION 0.4.5…0.5.3, Übersetzung 0.4.3).
- Heute: es hat 18 Schlüssel mehr als ru (Processor, Graphics, … Loading…) → echte Drift.

Status: **gemessen.** Check `test_i18n_key_parity_and_version_labels`.
- Grün auf HEAD: `Ran 4 tests ... OK`.
- Rot auf altem Stand (HEAD-Copy): `MacShell/lang: es-only=[18 keys]`, `MacInstaller/lang: es-only=[18 keys]`, `FAILED`.
- Version-Drift-Rot: alle vier lang-Dateien auf `0.4.3` gesetzt → `MacShell/lang/es.js version key 0.4.3 != VERSION 0.5.3` usw., `FAILED`.
- Duplikate: der Check zählt Dubletten je Datei; c8f6287-Beispiel (`No wallpapers match “` doppelt) würde `duplicate keys` melden (im Red-Proof nicht separat angefahren, Logik identisch zur Parity).


## Klasse K3 — `read -p` in POSIX-`sh`-Befehl

Vorkommen:
- e6ce4a1: MacBar.qml + MacDock.qml (2 Stellen) von `read -p`/`read -r -p` befreit, Test `test_input_safety.mjs` prüft MacBar/MacDock/SettingsWindow.
- `MacInstaller/shell.qml:251`: weiterhin `read -r -p 'Done. Press Enter to close ' _` in `sh -c`; vom Test nicht erfasst.

Status: **gemessen.** Check `test_no_bash_read_p_in_sh_commands`.
- Grün auf HEAD: `Ran 4 tests ... OK`.
- Rot auf altem Stand (HEAD-Copy): `MacInstaller/shell.qml:251: ... read -r -p 'Done. Press Enter to close ' _`, `FAILED (failures=1)`.
- Verhaltensbeleg: Auf diesem Rechner ist `/bin/sh -> bash` und `dash`/`busybox` fehlen (Befehl `command -v busybox dash posh mksh yash` leer). `bash --posix -c "<new>"` gibt den Prompt aus, `<old>` nicht — nicht ausreichend getestet, echter `dash`-Lauf fehlt (siehe „Nicht geprüft“).

### Hinweis `.artifacts/`
Die Checks lesen jetzt nur `git ls-files`. `.artifacts/` (große Artefakt-Kopien) steht in `.gitignore`; die frühere `rglob`-Variante hätte die Red-Proof-Kopien mitgezählt.


## Phase 2 — Property-Tests (Genius-Parser + Cache-Key, 7ea5d6e)

Neue Tests in `tests/test_genius_lyrics.py`: `GeniusParserPropertyTests`, `GeniusCacheKeyPropertyTests`.

- Parser-Property (500 deterministische Zufallsfälle, `random.Random(7)`): ausgeschlossener Teilbaum (`data-exclude-from-selection`) leakt keinen Text, erlaubter Text bleibt. **Rot auf altem Stand**: `OLD parser property fails 500/500`. **Grün auf HEAD**: `Ran 10 tests ... OK`.
- Cache-Key-Property: 8 nicht-ASCII-Paare kollidieren nicht; Normalisierung idempotent. **Rot alt**: `OLD cache-key collisions: [('______', ('周杰伦','稻香'), ('周杰伦','晴天'))]` (alter `re.sub([^a-zA-Z0-9])`-Schlüssel). **Grün HEAD**: Test bestanden.
- Grenzen: nur die Extraktion aus `data-lyrics-container`/`data-exclude-from-selection` (HTMLParser); echte Genius-HTML-Struktur nicht abgedeckt; Cache-Key-Property testet Kollisionsfreiheit auf einer festen Paarliste, nicht kryptografisch auf allen Eingaben.

### Nicht als Property umgesetzt (mit Grund)
- `buildFocusLua` (e6ce4a1): bereits durch `test_input_safety.mjs` mit konkreten Hostile-Inputs belegt (keine Eingabeklasse offen außer „beliebiger String“, schon abgedeckt). Kein Zusatz nötig.
- `select_variant` (canvas_fetcher): Fix in 7ea5d6e ist *nicht* im `select_variant` — die Funktion ist seit ab02aea unverändert; heutige Version ist korrekt (Cap + Host-Filter). Kein alter Fehler reproduzierbar → kein Property-Test (siehe unten, geprüft).
- `parseWifiStatus`/`splitNm` (6de444f): reine Refaktorierung + Fixture-Tests (`test_menubar_cc.mjs`) decken die Formate; `splitNm`-Roundtrip-Property hier gemessen (0 Fehler alte+neue Fassung identisch, da Funktion unverändert), also kein Regressionswert.
- `normalizeModeEntry` (cd60474): Sicherheits-Injektionen sind in `test_dock_settings.mjs` als konkrete Fälle abgedeckt; Property-Zusatz getestet (siehe unten).

## Phase 2 — weitere Properties / Modell

### normalizeModeEntry (cd60474) — Property in tests/test_dock_settings.mjs
- 648 kombinierte Fälle (mode × position × scale, inkl. Injection-Strings) bleiben innerhalb der sicheren Grammatik (mode `[A-Za-z0-9.@]+`, position `auto|-?NxN`, scale > 0 endlich). Grün: `normalizeModeEntry property: 648 combined cases stayed safe` + `ok`.
- Rot-Beleg: pre-cd60474 `MacDock.qml` hat gar kein `normalizeModeEntry` (ganze Funktion fehlt, `git show cd60474^`), Test lädt nicht. Zusätzlich schwächere Validierung (nur `e.mode === ""` abgelehnt) akzeptiert `x"; os.execute("id"); --` und `1920x1080"; }); os.exit(); {` → `unsafe mode accepted` 2×.
- Grenzen: prüft die vom Code erlaubte Grammatik, nicht ob hyprctl die Werte akzeptiert; kein Live-Hyprland.

### CaptureGate-Sturm (b98ef7e) — Property in tests/test_capture_safety.mjs
- Storm erst ab 4 Fehlern im 2000-ms-Fenster, hält 1200 ms, slotDelay monoton. Grün: `ok`.
- Rot-Beleg: pre-b98ef7e `CaptureGate.js` hat kein `isStorm`; `new Function(...)` wirft `isStorm is not defined` → jeder Fall rot (`RED-PROOF: old gate throws -> isStorm is not defined`).
- Grenzen: Zeit über injizierte `Date.now`-Fake; prüft nicht die echte Capture-Erzeugung in Qt.

### Launcher-Bereitschaft (8cf3462 → a7e1fbd → 16312c8) — erschöpfendes Modell in tests/test_quickshell_capture_fix.py
- `LauncherReadinessModelTest`: liest Schwelle + `cs()`-Marker direkt aus install.sh; Phase-Sweep über 1 Centisekunde bei 1000 Schritten. Invariante: Entscheidung hängt nur von echter verstrichener Zeit ab, nie von der Bruchteil-Phase; bei < 5 s nie „gestartet".
- Grün: `Ran 2 tests ... OK`, `test_threshold_is_501_centiseconds` + `test_decision_is_phase_independent_and_conservative`.
- Rot-Beleg a7e1fbd (500): Kopie mit `-ge 500` → `AssertionError: 500 != 501` und `True : delta 4.9999 must never be started`, `FAILED (failures=2)`.
- Rot-Beleg 8cf3462 (ganze Sekunden): `whole-second would fail on deltas: [4.55, 4.9, 4.99, 4.999, 4.9999]` (phasenabhängig).
- Grenzen: Modell bildet nur die Schwellen-Arithmetik ab, nicht die Watcher-/Fallback-Logik (die deckt die bestehende MATRIX in `LauncherTest` ab); kein echter qs-Start.

## Phase 3 — Kommentare

Durchsucht: `MacShell/*.qml|*.js`, `MacLock/*.qml`, `MacInstaller/*.qml`, `MacGreeter/*.qml` auf (a) reine Wiederholung des
Codes, (b) echte Einschränkung, (c) externe/Spec-Kommentare. Skripte in der Kommandoliste unten.

Gelöscht (reine Wiederholung; die Zuweisung darunter sagt dasselbe):
- `MacShell/GlassSwitch.qml`, `MacInstaller/GlassSwitch.qml`, `MacShell/GlassSegmented.qml`,
  `MacInstaller/GlassSegmented.qml`, `MacShell/GlassSlider.qml`: je `// glass` direkt über `property bool glass`.
- `MacShell/MacBar.qml`: `// brightness` direkt über `property real brightness`.
  (Die danebenstehenden Werte-Kommentare wie `// false: the knob stays…` bleiben — sie erklären Verhalten, nicht den Namen.)

Umgewandelt (Kommentar → Check, dann gelöscht):
- `MacLock/shell.qml:22` `// never hot-reload while holding the session lock: a half-edited config must not touch a live lock`
  über `settings.watchFiles: false`. Neuer Check `test_maclock_does_not_hot_reload` in tests/test_repo_invariants.py.
  Rot-Beleg: Kopie mit `settings.watchFiles: true` → `Regex didn't match ... must set settings.watchFiles: false`, FAILED. Grün auf HEAD.

Behalten mit Grund (Auszug):
- `MacLock/shell.qml:9-11` Prozessisolation, `MacGreeter/shell.qml:57-59` (greetd `sh -c`/kein `sh -lc`, externe Vorgabe),
  `MacShell/MacBar.qml:3336` (Passwort nur über stdin/`--ask`, Sicherheitseigenschaft), alle Kopfblöcke mit Installations-/
  IPC-Anleitungen (Nutzerdoku, keine Code-Wiederholung), `settings.watchFiles`-Nachbar in `shell.qml`-Kopf (Bedienhinweise).
- `MacLock/genius-lyrics.py:48,152`, `MacLock/canvas_fetcher.py:90` (externe Genius-/Apple-Struktur, nicht prüfbar).
- `install.sh:1582-1584` (Bereitschafts-Semantik; wird jetzt zusätzlich vom Modell geprüft) bleibt als Erklärung.

## Befehlsprotokoll (in Reihenfolge)

1. `git log --stat`, `git log --oneline`, `git show --stat <commits>` — Commit-/Fix-Historie.
2. Reviews gelesen: `~/agent-doc-ablation/macshell/review-r*.md`, `scripts/check.sh`,
   `tests/test_repo_invariants.py`.
3. `grep` über `qs -c mac(bar|dock)`, `quickshell/mac(bar|dock)`, i18n-Versionen, `read -p`,
   `XDG_RUNTIME_DIR:-/tmp` → Klassenbildung (K1–K3, H4).
4. `bash scripts/check.sh` (Baseline) → `Ran 56 tests … ALL CHECKS PASSED EXIT=0`.
5. Fixes K1 (MacBar/MacDock/shell), K3 (MacInstaller), K2 (ru-Schlüssel) + `sync-shared.sh --apply`.
6. Neue Checks in tests/test_repo_invariants.py; gezielt:
   `python3 -B -m unittest tests.test_repo_invariants.RepoInvariantsTest.test_no_stale_config_name_in_shipped_sources test_...test_i18n_key_parity_and_version_labels test_...test_no_bash_read_p_in_sh_commands` → OK.
7. Rot-Belege: `git worktree add --detach .artifacts/redk1b HEAD`, Check kopieren, K1/K3/K2
   gegen alte Dateien → je FAILED (Ausgaben in den Klassenabschnitten zitiert).
8. Phase-2-Property-Tests: `MacLock` alt via `git show 7ea5d6e^:…`, Parser 500/500 rot,
   Cache-Key-Kollision; `node tests/test_capture_safety.mjs`, `node tests/test_dock_settings.mjs`;
   Modell `python3 -B -m unittest tests.test_quickshell_capture_fix.LauncherReadinessModelTest`
   (grün) und Kopie mit `-ge 500` (rot).
9. Phase-3-Suche (Python-Skripte) für Wiederholungs-Kommentare; `// glass`/`// brightness`
   entfernt; `test_maclock_does_not_hot_reload` ergänzt, rot bei `watchFiles: true`.
10. `find … -name __pycache__ … -exec rm -rf` (der eigene Import legte `MacLock/__pycache__` an —
    vom `test_no_bytecode_or_archives` korrekt als rot gemeldet).
11. Volle Suite nach Phase 2 und 3: `flock … systemd-run … bash scripts/check.sh` → 65/66 Tests,
    `ALL CHECKS PASSED EXIT=0`.
12. Drei Commits (751f947, e58bfe4, f31b0da). Kein Push, kein Merge.
