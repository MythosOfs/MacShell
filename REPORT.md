# REPORT — Fehler unmöglich machen (MacShell)

Stand: Branch `MythosOfs/fehler-unmoeglich`, drei saubere Commits. Belege, Rohwerte und
Befehlsprotokoll stehen in `BELEGE.md`.

## Fehlerklassen (Phase 1)

Eine Klasse zählt ab zwei Vorkommen. Belege = Commit-SHAs; jede hat einen Check, der auf
dem alten Fehler rot und auf HEAD grün ist.

### K1 · Veralteter Config-Name `macbar`/`macdock` statt `MacShell`
- Vorkommen: Fix 926af85 (23 Hilfetext-Zeilen); danach blieben `MacShell/MacBar.qml:4`,
  `MacShell/MacDock.qml:4`, `MacShell/shell.qml:12-16` bei `qs -c macbar` /
  `~/.config/quickshell/macbar/`. Die Config heißt `MacShell` (install.sh:14,89,92).
- Check: `test_no_stale_config_name_in_shipped_sources` (Commit 751f947).
- Rot/grün: HEAD-Copy mit wieder eingebautem `qs -c macbar` → `FAILED (failures=1)` mit den
  drei Dateien; HEAD → `OK`. Behoben in MacBar/MacDock/shell.

### K2 · i18n-/Versions-Drift
- Vorkommen: c8f6287 (doppelte Schlüssel entfernt, 17 ru-Schlüssel ergänzt), 9c742a9
  („Sync drifted translations“, Versionsstring 0.4.3 → 0.5.3). Heute: es hatte 641 Schlüssel,
  ru 623 → 18 fehlten.
- Check: `test_i18n_key_parity_and_version_labels` (Commit 751f947): gleiche Schlüsselmengen,
  keine Duplikate, jeder sichtbare Versionsstring == `MacShell/VERSION`.
- Rot/grün: alte Kopie → `MacShell/lang: es-only=[18 keys]` / `MacInstaller/lang: …`,
  `FAILED`; alle vier lang-Dateien auf 0.4.3 → `version key 0.4.3 != VERSION 0.5.3`, `FAILED`;
  HEAD → `OK`. Fehlende ru-Schlüssel ergänzt.

### K3 · Bash-only `read -p` in `sh -c`
- Vorkommen: e6ce4a1 reparierte MacBar + MacDock (2 Stellen, mit Test); `MacInstaller/shell.qml:251`
  blieb `read -r -p` in `sh -c`.
- Check: `test_no_bash_read_p_in_sh_commands` (Commit 751f947).
- Rot/grün: alte Kopie → `MacInstaller/shell.qml:251: ... read -r -p ...`, `FAILED`; HEAD → `OK`.
  Aufruf auf `printf … ; read -r _` umgestellt.

## Property-Tests und Modelle (Phase 2)

Kein `hypothesis` im Repo und ohne `pip` nicht installierbar; daher deterministische
Zufalls-/Kombinationsschleifen im vorhandenen Framework (unittest bzw. Node-`assert`).

| Bereich | Test | deckt ab | Grenzen | alt rot? |
|---|---|---|---|---|
| Genius-Parser (7ea5d6e) | `GeniusParserPropertyTests` (test_genius_lyrics.py) | exkludierter `data-exclude-from-selection`-Teilbaum leakt nie, erlaubter Text bleibt (500 Fälle) | nur HTMLParser-Extraktion, echte Genius-Seite nicht | ja: 500/500 rot |
| Genius-Cache-Key (7ea5d6e) | `GeniusCacheKeyPropertyTests` | 8 nicht-ASCII-Paare kollidieren nicht, Normalisierung idempotent | feste Paarliste, keine Krypto-Aussage über alle Eingaben | ja: `周杰伦/稻香` vs `晴天` kollidierten |
| `normalizeModeEntry` (cd60474) | Property in test_dock_settings.mjs (648 Fälle) | mode/position/scale bleiben in sicherer Grammatik | prüft Grammatik, nicht hyprctl-Akzeptanz | ja: alte Datei hat die Funktion nicht; geschwächte Validierung akzeptiert Injection |
| CaptureGate-Sturm (b98ef7e) | Property in test_capture_safety.mjs | Storm ab 4 Fehlern/2 s, hält 1,2 s, slotDelay monoton | Fake-Zeit, keine echte Capture-Erzeugung | ja: altes Gate hat kein `isStorm` (wirft) |
| Launcher-Bereitschaft (8cf3462/a7e1fbd/16312c8) | `LauncherReadinessModelTest` (test_quickshell_capture_fix.py) | Schwelle+`cs()` aus install.sh; Entscheidung phasenunabhängig, <5 s nie „gestartet“ | nur Schwellen-Arithmetik, nicht Watcher/Fallback | ja: 500 Ticks (a7e1fbd) und ganze Sekunden (8cf3462) rot |

Implizite Invarianten / Modell: Die Launcher-Bereitschaft ist ein echter Zustands-/Zeitfehler
(drei Fixes derselben Klasse). Das Modell liest Schwelle und `cs()` direkt aus `install.sh`
und sweept die Bruchteil-Phase; rot bei 500 und bei ganzen Sekunden, grün bei 501.

Nicht als Property umgesetzt (Grund): `buildFocusLua`/`isValidFileName` (e6ce4a1) sind in
`test_input_safety.mjs` mit konkreten Hostile-Inputs belegt; `parseWifiStatus`/`splitNm`
(6de444f) ist Refactoring mit Fixture-Tests, `splitNm`-Roundtrip unverändert korrekt;
`select_variant` wurde in 7ea5d6e **nicht** angefasst (seit ab02aea unverändert, heute korrekt).

Befund/Gegenbeispiel: keiner offen — alle geprüften Eigenschaften halten auf HEAD.

## Kommentar-Bilanz (Phase 3)

- Gelöscht (reine Wiederholung): je `// glass` über `property bool glass` in
  `GlassSwitch`/`GlassSegmented` (MacShell + MacInstaller) und `GlassSlider`; `// brightness`
  über `property real brightness` in `MacBar.qml`.
- Umgewandelt (dann gelöscht): `MacLock/shell.qml` „never hot-reload while holding the session
  lock“ über `settings.watchFiles: false` → Check `test_maclock_does_not_hot_reload`
  (rot bei `watchFiles: true`).
- Behalten mit Grund: Prozessisolation (MacLock-Kopf), greetd-`sh -c`-Vorgabe
  (MacGreeter), Passwort-nur-stdin (MacBar), Installations-/IPC-Anleitungen in Kopfblöcken
  (Nutzerdoku, keine Code-Wiederholung), externe Genius-/Apple-Struktur (nicht prüfbar).

## Volle Suite grün

`flock ~/agent-doc-ablation/replicas.lock systemd-run --user --scope -p MemoryMax=4G nice -n 19 bash scripts/check.sh`
- Baseline (vor Änderungen): `Ran 56 tests in 76.911s`, `ALL CHECKS PASSED`, `EXIT=0`.
- Nach Phase 2: `Ran 65 tests in 79.467s`, `OK (skipped=2)`, `ALL CHECKS PASSED`, `EXIT=0`.
- Nach Phase 3: `Ran 66 tests in 76.256s`, `OK (skipped=2)`, `ALL CHECKS PASSED`, `EXIT=0`.
Log-Dateien: `.artifacts/baseline.log`, `.artifacts/phase2b.log`, `.artifacts/phase3.log`
(nicht committet, weil `.artifacts/` in `.gitignore` steht).

## Nicht geprüft

- Kein echter `dash`/`busybox` auf diesem Rechner (`command -v busybox dash posh mksh yash`
  leer; `/bin/sh -> bash`). Der K3-Check ist statisch; ein echter `dash`-Lauf des
  Installer-Prompts fehlt.
- Kein Live-Qt/Hyprland: qmltestrunner/offscreen für die geänderten QML-Dateien nicht
  einzeln gefahren; die Suite (qmllint + Runtime-Instanziierung) lief, aber ohne GPU/Monitor.
- Property-Tests nutzen deterministische Pseudozufälle, kein `hypothesis`-Shrinking.
- Die `install.sh`-Bereitschaft ist modelliert, nicht mit echtem `qs`-Start nachgefahren.
- Keine zweite Messreihe für Klasse H4 (predictable `/tmp`): als „nicht ausreichend
  getestet / nicht umgesetzt“ geführt, weil nur eine Fix-Runde mit Ausführungsrisiko belegt ist.
- Kein Push, kein Merge; Integrationsprüfung gegen `main` bleibt Chief.
