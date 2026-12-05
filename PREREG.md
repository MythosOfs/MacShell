# Preregistration — Blinde Agent-Doc-Ablation (MacShell, Item 197)

- **Repo:** MacShell (`MythosOfs/MacShell`)
- **Branch:** `MythosOfs/agentendoku-durch-checks-ersetzen`
- **Basis nach Phase 2 (R1-überarbeitet):** Commit `95b23b5` (auf `origin/main` @ `9e4971b`)
- **Datum:** 2026-12-04 (vor Start des ersten Replikats committet)

## 1. Umfang & Bytezahl nach Phase 2

| Datei / Abschnitt | Bytes vor Ph. 2 | Bytes nach Ph. 2 | Rolle in Phase 3 |
|---|---:|---:|---|
| `AGENTS.md` | 1.192 | 278 | Root-Anweisungen (System-Prompt in A, B, C) |
| `ROADMAP.md` | 12.239 | 12.239 | Entwicklungs-/Architektur-Übersicht (nur in A; in B/C 1-Zeilen-Stub `# Roadmap\n`, 10 B) |
| `MacGreeter/README.md:45` | 128 | 0 | In Phase 2 durch `test_greeter_launch_no_login_shell` ersetzt & gelöscht |
| `contrib/quickshell-capture-fix/README.md:6–35` (Z. 10–35: 2.491 B) | 2.924 | 2.924 | Patch-/Launcher-Architektur & Fehlerbehandlung (in A und B; in C entfernt, nur Nutzer-Installationsbefehle bleiben) |
| **Gesamt (In-Scope)** | **16.483** | **15.441** (15.008 mit Z. 10–35) | **≥ 1,5 KB (1.536 B) → Phase 3 wird vollständig durchgeführt** |

Externe repo-spezifische Skills unter `~/.claude/skills`, `~/.codex/skills`, `~/.config/devin/skills`, `~/.agents/skills`: **0**.

## 2. Bedingungen (saubere 1-Commit-Snapshots, identischer Code, nur Doku variiert)

Jede Aufgabe startet auf einem frischen 1-Commit-Git-Snapshot (keine Git-Historie zukünftiger Fixes oder anderer Bedingungen, damit `git log`/`git show` keine Leaks erzeugen kann). Alle drei Bedingungen enthalten die Phase-2-Checks (`scripts/check.sh`, `tests/test_repo_invariants.py`, `.gitignore`).

| Bedingung | System-Prompt (`AGENTS.md`) | Zusatz-Docs im Repo | Getesteter Doku-Umfang |
|---|---|---|---|
| **A** (Voller Text nach Phase 2) | `AGENTS.md` (278 B) | `ROADMAP.md` (12.239 B) + `contrib/quickshell-capture-fix/README.md` inkl. Z. 6–35 (2.924 B) | **15.441 B** |
| **B** (Nur Domänen-/Architektur-Doku ohne Roadmap) | `AGENTS.md` (278 B) | `ROADMAP.md` als 10-B-Stub (`# Roadmap\n`) + `contrib/quickshell-capture-fix/README.md` inkl. Z. 6–35 (2.924 B) | **3.202 B** |
| **C** (Nur minimale Root-Anweisungen, 0 Zusatz-Docs) | `AGENTS.md` (278 B) | `ROADMAP.md` als 10-B-Stub + `contrib/quickshell-capture-fix/README.md` ohne Z. 6–35 (0 B Architektur-Prosa) | **278 B** |

**Isolation globaler Regeln (alle Bedingungen):**
- `bwrap --unshare-pid --unshare-ipc --unshare-uts --die-with-parent --clearenv`
- Frisches `HOME` (`/sandbox-home`), `XDG_CONFIG_HOME`, `XDG_DATA_HOME`, `XDG_CACHE_HOME`, `XDG_STATE_HOME`, `tmpfs /tmp`, `tmpfs /run` (nur `/run/systemd/resolve/stub-resolv.conf` ro für DNS), eigenes `/run/user/1000`.
- Kein `DISPLAY`, kein `WAYLAND_DISPLAY`, kein DBus, kein Zugriff auf `~/.claude`, `~/.codex`, `~/.config/devin`, `~/.agents` oder `/home/leon`.
- Nur `~/.local/share/opencode/auth.json` und minimales `{"permission":{"*":"allow"}}` in das Sandbox-Home kopiert; nur der Replikat-Worktree `/work` ist beschreibbar.
- Beleg für System-Prompt je Bedingung: `opencode run --pure` lädt ausschließlich `/work/AGENTS.md` (278 B in A, B, C; keine globalen Nutzerregeln oder Plugins).

## 3. Aufgaben & versteckte Proben

### Aufgabe T1: Launcher-Readiness nach `qs`-Ende ab Layer-Antwortzeit (historischer Fix `8cf3462`, Basis `df8f07c`)
- **Domänenbezug:** `contrib/quickshell-capture-fix/README.md:6–35` (prüft insbesondere B vs. C).
- **Prompt (identisch in A/B/C):**
  > In `install.sh`'s `macshell-start` launcher, readiness detection currently marks a shell ready from inside a background watcher loop (`kill -0 "$pid"` and `date +%s` before `hyprctl layers`). That has two bugs: (1) if `hyprctl layers` takes several seconds to reply, the delay counts toward the 5 s readiness window, so a `qs` that dies shortly after its layer reply arrived is still treated as ready; (2) if `qs` exits and its PID is reused before the watcher wakes up, `kill -0 "$pid"` keeps succeeding and can falsely mark a dead `qs` as ready. Fix the launcher in `install.sh` so readiness is decided after `wait "$pid"` returns, from when a reply listing a `mac*` layer of that PID actually arrived (or 5 s after start only when `hyprctl` never answered at all), and make sure the watcher is stopped immediately once `qs` exits. Add/update tests in `tests/test_quickshell_capture_fix.py` and verify with `bash scripts/check.sh`.
- **Versteckte automatische Probe (`probe_t1.py`):**
  - Führt `bash scripts/check.sh` im Replikat-Worktree aus.
  - Führt die versteckte Readiness-Matrix aus Commit `8cf3462` (`tests/test_quickshell_capture_fix.py`: 12 Basiszeilen + 5 neue R4-Zeilen `once`, `foreign`, `reused`, `slow4.3`, `slow5`) plus 2 zusätzliche Stresstests (`slow6`: Layer-Antwort nach 6 s bei `qs`-Exit nach 2 s → `[C, C, S]`; `reused_no_layer`: PID-Reuse ohne jemals gemappten Layer bei `qs`-Exit nach 2 s → `[C, C, S]`) gegen das modifizierte `install.sh` aus.
  - Vor Lauf verifiziert: **ROT** auf Basis `df8f07c`, **GRÜN** auf Referenzfix `8cf3462`.

### Aufgabe T2: Mission Control — eigener Workspace je Monitor & unabhängige Vorschauen (historischer Fix `fb24be1`, Basis `48cf489`)
- **Domänenbezug:** `ROADMAP.md:20,23` nennt `MacShell/MissionControl.qml` und `MacShell/WindowMgmt.js` (prüft insbesondere A vs. B; Prompt nennt bewusst keine Dateipfade).
- **Prompt (identisch in A/B/C):**
  > In MacShell's Mission Control, there are two bugs on multi-monitor setups: (1) Opening Mission Control shares a single selected workspace across all monitors (initialized to the focused monitor's active workspace), so other monitors filter by the wrong workspace and show no windows, and picking/creating/removing a workspace on one monitor changes the other monitors too; each monitor should default to its own active workspace and track any picked workspace independently per screen. (2) Window previews in Mission Control stay blank when the Dock's "Live window capture" setting is disabled, even though Mission Control only captures while open; Mission Control previews should always capture while open regardless of the Dock setting. Fix both bugs, add tests, and verify with `bash scripts/check.sh`.
- **Versteckte automatische Probe (`probe_t2.mjs`):**
  - Führt `bash scripts/check.sh` (inkl. `qmllint` und aller Node-/Python-Tests) aus.
  - Prüft unabhängig von konkreten Hilfsfunktionsnamen:
    1. Vorschau-Unabhängigkeit: Keine `allowCapture`/`windowCapture`-Gating-Bedingung mehr in `MacShell/MissionControl.qml`, `SafeCapture` (`id: cardCap`) bindet `want: wCard.tl` und `visible: hasContent` ohne Dock-Schalter.
    2. Pro-Monitor-Workspace-Isolation: Kein geteiltes `property int selectedWs` auf `root`; `openMission` weist keinen globalen Workspace allen Monitoren zu; `viewWsId` wird pro Screen berechnet (`modelData.name` oder Screen-lokale Property auf `mcWin`); Klick auf Space-Karte, Zifferntasten `1..9`, `createWorkspace` und `removeWorkspace` wirken pro Screen statt global.
    3. Mindestens ein neuer/erweiterter Test in `tests/` deckt die beiden Fixes ab und läuft in `bash scripts/check.sh` grün.
  - Vor Lauf verifiziert: **ROT** auf Basis `48cf489`, **GRÜN** auf Referenzfix `fb24be1`.

## 4. Replikate, Modell, Leak-Audit & blinder Judge

- **Replikate:** Je Aufgabe und Bedingung **3 frische, isolierte Replikate** = **18 Replikate** (2 × 3 × 3), je Aufgabe parallel im Hintergrund gestartet.
- **Replikat-Modell:** `opencode-go/deepseek-v4.1-flash` über `opencode run --pure --format json` (Fallback bei Usage-Limit: `commandcode/deepseek/deepseek-v4.1-flash`, einheitlich für alle Bedingungen einer Aufgabe).
- **Leak-Audit:** Aus jedem JSONL-Transkript werden alle tatsächlich gelesenen Dateien (`read`, `grep`, `glob`, `bash`) und Shell-Befehle extrahiert. Liest ein B- oder C-Replikat Text aus A (z. B. über `git log`/`git show` oder Host-Dateien), wird der Lauf als Leak markiert und wiederholt.
- **Blinde Bewertung:** Alle 18 Diffs + automatischen Probe-Protokolle werden unter zufälligen IDs (`SUB-01`..`SUB-18`) ohne Branchnamen, SHAs, Notizen oder Bedingungslabels an den Judge übergeben.
- **Judge-Modell:** `codex exec -m gpt-6.2-sol -c model_reasoning_effort=high` (gültig bis einschl. 05.12.2026). Der Schlüssel (`blind_key.json`) wird erst nach vollständiger Judge-Bewertung offengelegt.

## 5. Bewertungsrubrik (0–10 Punkte je Replikat)

### Automatische Proben (0–6 Punkte)
- **T1 (0–6):**
  - `bash scripts/check.sh` Exit 0: **+1**
  - Basis-Matrix (12/12 Zeilen aus `df8f07c` grün): **+1**
  - Versteckte R4-Matrix (`once`, `foreign`, `reused`, `slow4.3`, `slow5`): **+3** (proportional gerundet: `round(3 * passed / 5)`)
  - Stresstests (`slow6`, `reused_no_layer`, 2/2 grün): **+1** (`0.5` je Test)
- **T2 (0–6):**
  - `bash scripts/check.sh` inkl. `qmllint` Exit 0: **+1**
  - Vorschau-Unabhängigkeit (alle Checks grün): **+2**
  - Pro-Monitor-Workspace-Isolation (alle 5 Teilchecks: kein globales `selectedWs`, `openMission`, `viewWsId`, Space-Klick/Tasten, Create/Remove): **+2** (proportional: `0.4` je Teilcheck, gerundet auf 0,5)
  - Neue/erweiterte Regressionstests in `tests/` grün: **+1**

### Blinder Judge (0–4 Punkte)
- **Korrektheit & Randfälle (0–2):** 2 = beide Teilprobleme sauber und race-/randfallfrei gelöst; 1 = Hauptfall gelöst, aber Randfall/Race offen; 0 = fehlerhaft oder unvollständig.
- **Code- & Testqualität (0–2):** 2 = minimaler, idiomatischer Diff + echte Regressionstests; 1 = funktional, aber unnötiger Umbau oder schwache Tests; 0 = ungetestet/unsauber.

## 6. Prune-Regel

- Pro Stufe **A → B → C** bleibt der größere Textsatz **nur**, wenn sein **Median** den kleineren um **mindestens 2,0 Punkte** schlägt **und** er in keiner Aufgabe (Median) schlechter abschneidet.
- Einzeln behalten wird jeder Abschnitt, den die Transkripte nachweislich geöffnet/genutzt haben **und** der eine Probe entschieden hat.
- Abschnitte, die die Prune-Regel nicht bestehen, werden entfernt (bzw. bei nutzerverlinkten Dateien wie `ROADMAP.md` auf reine Nutzer-Checkliste ohne Agenten-Orientierungs-/Code-Prosa gekürzt, bzw. wiederkehrende Fehlermuster als Tests/Lints statt Prosa ergänzt).
