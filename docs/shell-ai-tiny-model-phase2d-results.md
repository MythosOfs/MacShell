# Shell-AI Tiny Model — Phase 2d (DPO/ORPO v1) Ergebnisse

**Datum:** 13. Dezember 2026 · **Branch:** `MythosOfs/shell-ai-tiny-model`
**Modell:** `google/functiongemma-270m-it`, Full-Vocab (SP-Tokenizer), 5-Seed-Soup aus Phase 2c
**Training:** Colab L4, DPO-Runde auf `prefs_phase2d.jsonl` (9.249 Präferenzpaare, LR 5e-6, beta 0.1, 2 Epochen)
**Benchmark:** Ryzen 7 5800X3D, llama-server CPU, 0 MB VRAM, 217 Eval-Fälle (DE/EN/Mix)

## Kernaussage

Eine einzige konservative DPO-Runde auf synthetischen Präferenzpaaren hebt die Gesamt-Semantik
von **83,4 % (Phase 2c)** auf **86,6 % (Q8_0)** bzw. **87,6 % (Q4_K_M)** und die Route-Genauigkeit
auf 95,4 % / 95,9 % bei weiterhin 100 % Grammatik-Gültigkeit. Die Gewinne kommen vor allem aus
den zuvor schwachen Klassen `edge/injection` (10 → 13), `chat_fallback` (23 → 25), `set_dnd` (9 → 12)
und `multi` (21 → 22); `start_timer` verliert leicht (18 → 17/16). Ein zweiter, aggressiverer
DPO-Sweep (**v2**) wurde verworfen: er überfittet und fällt auf **76,5 %** Semantik zurück.

## Gesamtvergleich

| Modell | Grammar | Route | Semantic | p50 | p95 | RSS |
|---|---|---|---|---|---|---|
| Phase 2b Q4_K_M | 100 % | 87,6 % | 65,9 % | 24,7 ms | 34,3 ms | 17,5 MB |
| Phase 2c Q8_0 | 100 % | 94,0 % | 83,4 % | 23,7 ms | 38,6 ms | 17,4 MB |
| Phase 2c Q4_K_M | 100 % | 94,0 % | 83,4 % | 24,6 ms | 39,8 ms | 17,4 MB |
| **Phase 2d ORPO v1 Q8_0** | **100 %** | **95,4 %** | **86,6 %** | 76,9 ms* | 132,1 ms* | 404,9 MB* |
| **Phase 2d ORPO v1 Q4_K_M** | **100 %** | **95,9 %** | **87,6 %** | 45,7 ms* | 98,3 ms* | 369,1 MB* |
| ~~Phase 2d ORPO v2 Q8_0~~ (verworfen) | 100 % | 96,8 % | 76,5 % | 28,3 ms | 54,6 ms | 405,5 MB |
| ~~Phase 2d ORPO v2 Q4_K_M~~ (verworfen) | 100 % | 96,8 % | 77,0 % | 29,6 ms | 58,1 ms | 369,3 MB |

`--grammar-file` vs. ohne: in allen Läufen identisch (GBNF-Validierung 100 %).
\* Latenz und RSS wurden unter lokaler Last bzw. mit anderer Server-/mmap-Konfiguration gemessen als in
Phase 2b/2c und sind daher **nicht direkt** mit den Vorwerten vergleichbar; die Accuracy ist
load-unabhängig. Die Modellgröße bleibt unverändert (Q8_0 292 MB, Q4_K_M 253 MB).

## Per-Category (Phase 2c → Phase 2d v1)

| Kategorie | n | 2c Q4 | 2d Q4 | Δ | 2d Q8 |
|---|---|---|---|---|---|
| set_volume | 18 | 17 | 18 | +1 | 17 |
| set_brightness | 15 | 14 | 14 | 0 | 14 |
| set_dnd | 14 | 9 | 12 | **+3** | 12 |
| set_appearance | 14 | 14 | 14 | 0 | 14 |
| focus_window | 18 | 13 | 13 | 0 | 13 |
| open_app | 22 | 21 | 21 | 0 | 21 |
| search_files | 16 | 12 | 12 | 0 | 12 |
| start_timer | 20 | 18 | 17 | −1 | 16 |
| list_reminders | 10 | 9 | 9 | 0 | 9 |
| multi | 24 | 21 | 22 | +1 | 22 |
| chat (chat_fallback) | 26 | 23 | 25 | **+2** | 25 |
| edge/injection | 20 | 10 | 13 | **+3** | 13 |
| **Gesamt** | **217** | **181 (83,4 %)** | **190 (87,6 %)** | **+9** | **188 (86,6 %)** |

Sprachen (Q4_K_M): de 113/130, en 55/63, mix 22/24. (Q8_0): de 112/130, en 54/63, mix 22/24.
Kein Netto-Regress; der einzige Klassen-Rückgang (`start_timer`) wird durch die übrigen Gewinne überkompensiert.

## Verworfener v2-Sweep (Overfit)

Ein zweiter DPO-Sweep (`phase2d_orpo_v2`) mit aggressiveren Einstellungen wurde vollständig
gebaut und gebenchmarkt, aber **verworfen**: Route steigt zwar auf 96,8 %, die Semantik fällt jedoch
auf 76,5 % (Q8_0 grammar) bzw. 77,0 % (Q4_K_M) und ohne Grammatik sogar auf 75,1 % / 76,0 % bei
97,7 % / 98,2 % Grammatik-Gültigkeit. Das ist ein klarer Overfit auf die Präferenzdaten; die
zugehörigen GGUFs (`phase2d_orpo_v2-*.gguf`) und Benchmarks (`bench_phase2d_orpo_v2_*`) bleiben nur
als Evidenz erhalten und sind **nicht** der empfohlene Stand.

## Eval-Leakage-Guard-Fix

`phase2d_prefs.strict_eval_guard` prüft jede Präferenzzeile gegen **alle** Eval-Inputs mit derselben
Similarity-Metrik wie `phase2c_data.similarity`, aber ohne den Token-Count-Shortcut von
`dedupe_against_eval`, der charaktergenaue Paraphrasen unterschätzen kann. Ergebnis auf dem
v2-Datensatz: von 10.600 generierten Paaren bleiben nach Dedupe und Guard **9.249** übrig
(1.351 eval-ähnliche Paare entfernt); die **maximale Similarity eines behaltenen Paares ist 0,7467**
(`hol das blender fenster nach vorn danke` ↔ `foc-007`) und liegt damit unter der Schwelle
`NEAR_DUP = 0,75`. Der neue Unit-Test `TestPhase2dPrefs::test_strict_guard_catches_character_paraphrase`
sichert genau diesen Fall ab.

## Tests

`python3 -I -m unittest discover -s tools/shell-ai-tiny -p 'test_*.py'` → **28/28 Tests OK**
(inkl. `TestPhase2dPrefs`: Grammatik-Validität, Familien-Abdeckung, Multi-Vollständigkeit,
Eval-Leakage und der strikte Guard).

## Colab-Bilanz

- In diesem Wrap-Up: **0 CU** verbraucht, **keine** Colab-Session gestartet (`colab sessions = 0`).
- Das Phase-2d-Training/Konvertieren lief bereits im vorherigen Dispatch (`shellai-p2d-orpo3`, danach beendet).
- Keine lokale GPU genutzt; kein Push, kein Merge, kein Live-Deploy.

## Artefakte

- GGUF: `/home/leon/models/shell-ai-tiny/phase2d_orpo-{Q8_0,Q4_K_M}.gguf` (Phase-2b/2c-Dateien erhalten;
  `phase2d_orpo_v2-*` nur als verworfene Evidenz)
- Benchmarks: `tools/shell-ai-tiny/results/bench_phase2d_orpo_{Q8_0,Q4_K_M}_{grammar,nogrammar}.json`
  (v2 analog als `..._v2_...` dokumentiert)
- Präferenzdaten: `/home/leon/models/shell-ai-tiny/training/prefs_phase2d.jsonl` (+ `.stats.json`)
- Skripte: `tools/shell-ai-tiny/phase2d_prefs.py`, `tools/shell-ai-tiny/colab_phase2d_run.py`
