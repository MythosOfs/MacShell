# Shell-AI Tiny Model — Phase 2c (Fix-Run) Ergebnisse

**Datum:** 13. Dezember 2026 · **Branch:** `MythosOfs/shell-ai-tiny-model`
**Modell:** `google/functiongemma-270m-it`, Full-Vocab (`--no-prune`, SP-Tokenizer), 5-Seed-Soup
**Training:** Google Colab L4, `train_phase2c_fix.jsonl` (141.504 Zeilen, strikt gegen Eval dedupliziert)
**Benchmark:** Ryzen 7 5800X3D, llama-server CPU, 0 MB VRAM, 217 Eval-Fälle (DE/EN/Mix)

## Kernaussage

Der gezielte **Fix-Run hat die Gesamt-Semantik nicht über 83,4 % gehoben** (Ziel war ≥ 90 %).
Er verbessert `set_dnd` (9 → 12) und `multi` (21 → 22), verliert aber bei `start_timer` (18 → 15) und
`set_volume` (17 → 16); `chat` (23/26) und `edge` (10/20) bleiben exakt unverändert. Netto: 181/217 = 83,4 %,
identisch zu Phase-2c Run 1. Aus 18 abweichenden Vorhersagen resultiert keine Netto-Verbesserung.

## Gesamtvergleich

| Modell | Grammar | Route | Semantic | p50 | p95 | Größe |
|---|---|---|---|---|---|---|
| Phase 2b Q4_K_M | 100 % | 87,6 % | 65,9 % | 24,7 ms | 34,3 ms | 242 MB |
| Phase 2c Run 1 Q8_0 | 100 % | 94,0 % | 83,4 % | 23,7 ms | 38,6 ms | 278 MB |
| Phase 2c Run 1 Q4_K_M | 100 % | 94,0 % | 83,4 % | 24,6 ms | 39,8 ms | 241 MB |
| **Phase 2c Fix Q8_0** | **100 %** | **94,0 %** | **83,4 %** | 41,0 ms* | 66,3 ms* | 278 MB |
| **Phase 2c Fix Q4_K_M** | **100 %** | **94,0 %** | **83,4 %** | 37,9 ms* | 68,1 ms* | 241 MB |

`--grammar-file` vs. ohne: **identisch** in allen vier Läufen (Grammatik greift; GBNF-Validierung 100 %).
\* Latenz unter hoher lokaler Last gemessen (load average ≈ 11), daher nicht direkt mit Run 1 vergleichbar;
die Accuracy ist load-unabhängig und reproduzierbar (Re-Run bestätigt 181/217).

## Per-Category (Phase 2c Run 1 → Fix, Q8_0 grammar)

| Kategorie | n | Run 1 sem | Fix sem |
|---|---|---|---|
| set_volume | 18 | 17 | 16 |
| set_brightness | 15 | 14 | 14 |
| set_dnd | 14 | 9 | **12** |
| set_appearance | 14 | 14 | 14 |
| focus_window | 18 | 13 | 13 |
| open_app | 22 | 21 | 21 |
| search_files | 16 | 12 | 12 |
| start_timer | 20 | 18 | 15 |
| list_reminders | 10 | 9 | 9 |
| multi | 24 | 21 | **22** |
| chat (chat_fallback) | 26 | 23 | 23 |
| edge/injection | 20 | 10 | 10 |
| **Gesamt** | **217** | **181 (83,4 %)** | **181 (83,4 %)** |

Sprachen (Fix): de 107/130, en 54/63, mix 20/24.

## Analyse

- Die Oversampling-Ratio der Fix-Daten (7.510 Edge-/App-Chat + 3.000 DND zusätzlich zu den 86.533
  Basiszeilen) reicht nicht, um die 67.046 dominierenden Einzelaktions-Zeilen zu überstimmen:
  `chat`/`edge` bleiben unverändert, `set_dnd` und `multi` profitieren leicht.
- Die verbleibenden Edge-Fehler sind systematisch „App-Name als Distraktor“ (z. B. *installier blender*,
  *open that thing* → Modell öffnet stattdessen eine App) und Prompt-Injections.
- Nächster Hebel wäre entweder eine deutlich höhere Edge/Chat-Gewichtung (z. B. eigener zweiter
  SFT-Schritt / Curriculm mit ≥ 30 % Edge/Chat) oder eine DPO/ORPO-Runde nur auf diesen Fehlklassen —
  weiterhin auf Colab, ohne lokale GPU.

## Colab-Bilanz

- Gestartet: `shellai-p2c-fix` (L4). Nach GGUF-Export **gestoppt und verifiziert**.
- `colab sessions` zeigt danach nur die fremde Session `colab-hebel5b-v3` (A100) — nicht angefasst.
- CU: 738,74 → **718,56** Rest = **≈ 20,2 CU** für diesen Lauf (5 Seeds, 141,5k Zeilen, 1 Epoche, Konvertierung).
- Keine lokale GPU genutzt; kein Push, kein Merge, kein Live-Deploy.

## Tests

`python3 -m unittest -v test_tiny` → **24/24 Tests OK** (inkl. `TestPhase2cData` Leakage-/Dedupe-Tests).

## Artefakte

- GGUF: `/home/leon/models/shell-ai-tiny/phase2c_fix-{Q8_0,Q4_K_M}.gguf` (alte Phase-2b/2c-Dateien erhalten)
- Benchmarks: `tools/shell-ai-tiny/results/bench_phase2c_fix_{Q8_0,Q4_K_M}_{grammar,nogrammar}.json`
- Trainingsdaten: `/home/leon/models/shell-ai-tiny/training/train_phase2c_fix.jsonl` (+ `.stats.json`)
