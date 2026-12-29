# Bekannte sichtbare E2E- und Dogfood-Fehler

Offen: **0** (Stand 2026-12-28, Commit `072012d1`). Ein Fehler zählt erst als behoben, wenn seine Prüfung auf dem alten Stand
rot und auf dem neuen grün ist. Neue Fehler kommen mit Schritten, Bild und Prüfung in diese Tabelle.

Die fünf Fehler aus Dogfood-Runde 10 (Item 712) hat `9f61fb9f` behoben. Item 1783 hat das nachgestellt: dasselbe Harness
gegen `9f61fb9f^` (alle fünf rot) und gegen `072012d1` (alle grün).

| Fehler | Schritte | Prüfung und Bild | vorher | jetzt |
|---|---|---|---|---|
| „Über“-Fenster bekommt hinter einer App keinen Fokus | „Über“ öffnen, App davor anklicken, Apple-Menü → „Über“ | S8 `r11-about-refocus` | Fokus bleibt bei der App | Fokus auf „Über“ |
| TypeError beim Abziehen eines Monitors | mit Widgets einen Monitor an- und abstecken | S15 Hotplug (Log) | `Desktop.qml:859`, Shell danach beendet | keine Meldung, Shell läuft |
| Schreibtischsymbole scheinen durch Mitteilungen | Symbole oben rechts, Banner oder Mitteilungszentrale öffnen | S6 `r11-banner-*`, `r11-center-*` | bis 3228 Pixel sichtbar | 0 Pixel |
| Symbolnamen auf hellem Hintergrund unlesbar | helles Design, sehr helles Hintergrundbild | S15 `r11-label-light` | Kontrast 1,62 | 6,61 |
| Dunkles Kontrollzentrum über hellem Fenster unlesbar | dunkles Design, weißes Fenster dahinter | S5 `r11-cc-dark-white-window` | Kontrast 1,55 | 5,57 |

Nachstellen: `git archive 9f61fb9f^ MacShell shared | tar -x -C <dir>`, dann
`python3 -I tests/e2e_interactive_hyprland.py --only S5,S6,S8,S15 --src <dir>/MacShell --out <leeres dir>`.
