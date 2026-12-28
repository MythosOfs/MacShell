# Design-Prinzipien: MacShell

**P1.** Wir wählen Verbesserungen, die Leon am Desktop spürt, statt einer schnelleren `scripts/check.sh` — weil deren Laufzeit ihn nicht interessiert; sie muss nur grün sein.

**P2.** Wir wählen privates Headless-Hyprland statt Tests in der laufenden Sitzung — weil Leons Maus, Tastatur, Live-Hyprland und Live-`qs` tabu sind, auch für „nur kurz neu laden“.

**P3.** Wir wählen Bedienung wie ein Nutzer (klicken, tippen, Screenshot) statt Tests, die Quelltextzeilen festhalten — weil solche Tests grün blieben, während Fenster den Fokus verloren (Item 1728).

**P4.** Wir wählen zwei getrennte Prozesse, `MacShell/` und `MacLock/`, statt einer gemeinsamen Shell — weil ein Absturz der Shell den Sperrbildschirm nicht mitreißen darf.

**P5.** Wir wählen Ereignisse statt Polling und Dauer-Timern — weil die Shell den ganzen Tag läuft und im Leerlauf 0 % CPU brauchen soll.

**P6.** Wir wählen, VRAM nach dem Schließen freizugeben, statt jede Fläche für den nächsten Aufruf vorzuhalten — weil Spiele und lokale Modelle dieselbe GPU brauchen. Freigegeben wird nur, was danach noch in ≤ 16 ms öffnet und im Screenshot gleich aussieht.

**P7.** Wir wählen echtes Liquid Glass mit gedeckelten Kosten statt bloßem Blur — weil Blur allein nicht wie macOS aussieht. Beurteilt wird es vor einem echten Hintergrundbild, nie vor Grau.

**P8.** Wir wählen vollständiges Deutsch statt englischer Reste — weil Leon die Oberfläche auf Deutsch benutzt; die Suche versteht beide Sprachen (Item 1694).

**P9.** Wir wählen die Lua-Syntax von Hyprland 0.55+ (`hl.*`) statt Rückwärtskompatibilität — weil nur Leons aktuelles Hyprland zählt.

**P10.** Wir wählen Zeitgrenzen nur unter `MACSHELL_STRICT_TIMING=1` statt in jedem Lauf — weil sie unter Last den Rechner messen, nicht die Shell. Hängegrenzen gelten immer.
