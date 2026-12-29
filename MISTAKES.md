# Wiederkehrende Fehler in MacShell

Grundlage sind die Fix-Commits an `MacShell/MacBar.qml` vom 01.12. bis 29.12.2026 und dieselben Fehler in den Nachbardateien.
Eine Klasse zählt ab zwei belegten Commits. Vor einem Fix hier nachsehen: Gehört er in eine Klasse, den genannten Test erweitern statt einen zweiten danebenzustellen.
Alle Tests stehen in `tests/test_repo_invariants.py`, laufen in `scripts/check.sh` und prüfen den ausgelieferten Code im ganzen Repo.

| # | Fehlerklasse | Belege | Check | Stattdessen |
|---|---|---|---|---|
| M1 | `pgrep -f` / `pkill -f` trifft die eigene `sh -c`-Shell oder jeden Prozess, der den Namen nur erwähnt | `c649d6df`, `b8071d66`, `c67a1b4e` | `test_process_patterns_do_not_match_their_own_command` | `-x` mit Prozessnamen, verankertes Muster als `$1`, bei Quickshell `qs --no-duplicate` |
| M2 | `pkill -x mpvpaper` beendet oder pausiert auch Player, die der Nutzer selbst gestartet hat | `c649d6df`, `9c93ae0d`, `eaee07cd` | `test_only_own_mpvpaper_is_signalled` | nur die eigene Gruppe: `pgrep -g "$g" -x mpvpaper`, aus QML `macshell-setwall.sh --stop` |
| M3 | `pw-play` ohne Zeitlimit hängt für immer, wenn PipeWire oder das Audiogerät klemmt | `cd98a65c`, `fe1c9ccc` | `test_sounds_are_time_limited` | `timeout -k 2 10 pw-play …` |
| M4 | Ein `Process`, den mehrere Funktionen starten, verliert den neuen Befehl, solange der alte läuft | `b8071d66`, `0b3020ec` | `test_shared_process_does_not_drop_commands` | eine Startfunktion mit Warteplatz wie `wpRun`, sonst vorher `running` abfragen |

Grenzen: M1 prüft keine Muster aus Variablen und in `.sh`-Dateien nur den Text von `sh -c`, weil ein direktes `pgrep -f` im Skript die eigene Shell nicht trifft. M4 prüft keinen `Process` mit nur einer Startstelle, weil dort oft ein Busy-Flag oder ein gesperrter Knopf schützt.
