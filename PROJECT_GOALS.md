# Projektziele: MacShell

Gelungen, wenn jede Fläche im selben Frame da ist, im Leerlauf nichts läuft und nichts kaputt aussieht.

Ist-Werte: Runde 10 des Desktop-Ledgers (`c703c7ee`, 23.12.2026; Gate dort wegen zweier UI-Fehler rot). Regeln für jede Zeile: Ein Ziel gilt nur, wenn die Invariante im selben Lauf hält. „BAUEN“ heißt: zuerst den Messbefehl bauen, vorher gilt die Zeile als nicht erfüllt. „unbekannt“ heißt: noch nie gemessen; zeigt die erste Messung, dass der Stand schon besser ist als das Ziel, wird das Ziel nachgeschärft.

`BENCH` = `python3 -I tests/e2e_interactive_hyprland.py --bench-ui 7 --compare-baseline main` (reiht sich selbst in `worker-job` ein).

| Subsystem | Metrik | Ist-Stand | Ziel | Messbefehl | Hard-Invariant |
|---|---|---|---|---|---|
| Start | kalt bis Leiste und Dock stehen (`shell_layers_ready_cold_ms`) | 491 ms statt 1084 ms auf `main` im selben Lauf (Item 1780, 29.12.2026, Median aus je 10 Starts im Wechsel, Last um 30; auf ruhigem Host war `main` 536 ms, neu dort noch nicht gemessen) | ≤ 150 ms | `BENCH` | alle Elemente sichtbar und klickbar, 0 QML-Warnungen |
| Popups und Panels | Öffnen je Fläche, p99 | nicht erreicht: 29 Flächen, p99 10–155 ms, nur Lautstärke und Uhr ≤ 16 ms (Host unter Last, je 11-mal; 29.12.2026); erste Taste verloren 0 von 348, vorher 180 von 319 | ≤ 16 ms (1 Frame bei 60 Hz) | `python3 -I tests/e2e_interactive_hyprland.py --only S21 --popup-runs 11` | erster Frame zeigt Inhalt, erster Tastendruck geht nicht verloren |
| Spotlight | letzte Taste bis letzte sichtbare Änderung der Trefferliste | 42 ms statt 261 ms („kit“, Median aus 3; Dateisuche 63 ms, 1 Probe; Item 1781, 29.12.2026, PC unter Last) | ≤ 30 ms | BAUEN: Bildfolge ab der letzten Taste in `BENCH` (`spotlight_search_settle_ms` taugt nicht: zeigt auf einem Standbild schon rund 122 ms, `spotlight_settle_floor_ms`) | gleiche Treffer, gleiche Reihenfolge |
| Einstellungen | Öffnen ab Eingang des IPC-Aufrufs in der Shell bis Fenster mit Fokus | kalt rund 36 ms, warm rund 9 ms (errechnet: 59,5 und 32,4 ms gemessen, minus rund 23 ms leerer `qs ipc`-Aufruf; kalt nur 2 Proben; Item 1781, 29.12.2026, PC unter Last) | kalt ≤ 30 ms, warm ≤ 16 ms | BAUEN: Zeitstempel beim IPC-Eingang (`scripts/gate.sh` misst den `qs ipc`-Prozess mit) | Fenster hat danach den Fokus |
| Leerlauf | CPU | 0,0 % | halten: 0,0 % | `BENCH` | Uhr, Akku, Mitteilungen bleiben aktuell |
| Leerlauf | RAM von `qs` | 391 MB | ≤ 200 MB | `BENCH` | Öffnen bleibt ≤ 16 ms |
| VRAM | Leerlauf | 156 MB | ≤ 100 MB | `scripts/gate.sh --out LEERER_ORDNER` | Glas im Screenshot gleich |
| VRAM | Deckel unter Benutzung (Spitze) | 245 MB | ≤ 160 MB, hart | `scripts/gate.sh --out LEERER_ORDNER` | kein Flackern beim Öffnen |
| VRAM | Zuwachs über 100 Öffnen/Schließen-Zyklen | 15,7 MiB (vorher 48,9), davon 4,0 nach dem ersten Zyklus | 0 MiB | `GATE_MODE=leak GATE_OUT=LEERER_ORDNER worker-job --kind e2e --gpu shared --class light --vram-gib 0.8 --run-timeout 9000 scripts/gate/stack.sh MacShell` | Zyklen öffnen wirklich jede Fläche (Screenshot-Stichprobe) |
| Bedienung | bekannte sichtbare E2E- und Dogfood-Fehler | 0 | 0 | `docs/visible-bugs.md` (Schritte und Prüfung je Fehler) | ein Fehler gilt erst nach Nachstellen als behoben |
| Bedienung | E2E-Szenarien | 20/20, zweimal | 100 % in 10 Läufen am Stück, 0 Flakes | `python3 -I tests/e2e_interactive_hyprland.py`, 10-mal | kein Szenario gestrichen, nur privates Headless-Hyprland |
| Zeitbudgets | S12 (50 ms) und S17 (CPU in Pause) | nicht erreicht: S12 0 von 2 Läufen, Median 50,2 und 50,0 ms (Grenze: unter 50; Messraster rund 17 ms, also drei Bilder); S17 1 von 2 (einmal 3,33 statt höchstens 3 ms/s über „kein Player“); ruhiger Host, 29.12.2026 | 100 % | `MACSHELL_STRICT_TIMING=1 python3 -I tests/e2e_interactive_hyprland.py --only S12,S17` | Budget wird nie erhöht |
| Live-Sitzung | Störungen der laufenden Sitzung durch Tests | 0 in einem ganzen E2E-Lauf (12 Stacks, 11 086 Prozesse; Item 1828, 29.12.2026) | halten: 0 | `python3 -I tests/measure_live_isolation.py`; Negativ-Test: `tests/test_live_isolation_e2e.py` | Maus, Tastatur, Live-`qs` unberührt |
| Sicherheitsnetz | rote Prüfungen | 0 (Laptop-Container, dort ohne gerenderte Scroll-Prüfung; Item 1828, 29.12.2026) | halten: 0 | `bash scripts/check.sh` | keine Prüfung entfernt |
