# Preregistration — Agent-Doc-Ablation (MacShell, Item 197)

- **Repo:** MacShell (`MythosOfs/MacShell`)
- **Branch:** `MythosOfs/agentendoku-durch-checks-ersetzen`
- **Stand nach Phase 2:** Commit `c944edc` (auf Basis `origin/main` @ `9e4971b`)
- **Datum:** 2026-12-04

## Ergebnis Schwellwertprüfung (Phase 3 entfällt)

| Messung | Datei(en) | Bytes | Schwelle (1,5 KB = 1.536 B) |
|---|---|---:|---|
| Vor Phase 2 | `AGENTS.md` (0 weitere Agentendocs, 0 repo-eigene Skills) | 1.192 | bereits darunter |
| **Nach Phase 2** | **`AGENTS.md` (0 weitere Agentendocs, 0 repo-eigene Skills)** | **278** | **unterschritten (-81,9 % unter Schwelle)** |

Gemäß Aufgabenstellung:

> Hat das Repo nach Phase 2 weniger als 1,5 KB Agententext, entfällt Phase 3: Schreib das mit Bytezahl in `PREREG.md` und `REPORT.md` und geh zu Phase 4.

**Phase 3 (blinde Ablation mit Replikaten und Judge) wird daher nicht ausgeführt.**

## Verbleibender Agententext nach Phase 2 (278 Bytes, 5 Zeilen)

- `AGENTS.md` (278 Bytes):
  1. `Keep MacShell/ and MacLock/ as separate Quickshell configs (own process so a shell crash cannot take down the lock screen).` (J — Architekturentscheidung)
  2. `Target Hyprland 0.55+ Lua syntax (hl.*) for new Hyprland config and dispatches.` (J — Ziel-API-Entscheidung)
  3. `Verify before committing: bash scripts/check.sh` (J — lokaler Verify-Einzeiler)

Alle weiteren Markdown-Dateien im Repo (`README.md`, `ROADMAP.md`, `MacLock/README.md`, `MacGreeter/README.md`, `contrib/*/README.md`, `docs/DEBIAN.md`) sind reine Nutzer-/Installationsdokumentation ohne Agentenanweisungen. Externe Skills unter `~/.claude/skills`, `~/.codex/skills`, `~/.config/devin/skills` und `~/.agents/skills` enthalten 0 MacShell-Repo-Skills.
