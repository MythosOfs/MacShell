# Shell-AI Tiny Model — Phase 2 Ausführungsergebnisse (live, Go/No-Go)

**Datum:** 12. Dezember 2026 · **Branch:** `MythosOfs/shell-ai-tiny-model`
**Status:** Pipeline lief auf Colab durch (Datengen → Pruning → 5-Seed-FT → Soup → GGUF). **Blocker:** der *geprunte* Gemma-GGUF ist noch nicht produktionstauglich (Tokenizer/GGUF-Encoding), Details unten. Kein Push, kein `qs`-Neustart, `shell-ai.py` unverändert.

## 1. Colab-Session-Hygiene (Item 439)

- Vor jedem Start geprüft: die fremde Session `autocorrect-strata` (personal-autocorrect, A100) war **durchgehend aktiv und wurde nie angefasst**.
- Nur **eigene** Sessions (`shellai-p2-*`) erstellt und am Ende gestoppt; `colab sessions` zeigt danach nur die fremde Session.
- **Verbrauchte Colab-CUs: ≈ 29,3** (Kontostand 880,07 → 850,75), inkl. A100-Fehlversuche/H100-Ablehnung.

## 2. Abweichungen vom Plan B (A100-80 Teacher + L4 Training)

- **A100-80 nicht verfügbar:** zunächst vom (fremden) Item-439-Job belegt, danach HTTP 503 (Kapazität).
- **H100 nicht verfügbar** für dieses Konto (Backend lehnt `--gpu H100` ab).
- **FP8 läuft nicht auf A100** (Compute Capability 8.0; vLLM-FP8 braucht Ada/Hopper). Daher Teacher auf **L4** mit **`Qwen/Qwen2.5-14B-Instruct-AWQ`** (Apache-2.0, vLLM-AWQ, passt in 23 GB) statt Qwen4-35B-FP8.
- Ergebnis rechtfertigt es: 61k saubere, deduplizierte DE/EN/Denglisch-Zeilen.

## 3. Was tatsächlich lief (Artefakte)

| Schritt | Ergebnis |
|---|---|
| Teacher-Generierung (vLLM, Qwen2.5-14B-AWQ, L4) | **61.229** grammar-verifizierte, deduplizierte Zeilen (`train.jsonl`, 5,27 MB), ~15 min |
| Vocab-Pruning (`unsloth/functiongemma-270m-it`) | 262.146 → **10.698** Tokens (Coverage 1.0), `token_map.json` + `prune_report.json` |
| 5-Seed Full-FT + Soup (L4, 1 Epoche, bf16, LR 2e-4) | erfolgreich (~27 min), Modell gespeichert |
| GGUF-Export | **Q8_0 = 114,5 MB**, **Q4_K_M = 76,1 MB** |

Ablage: `/home/leon/models/shell-ai-tiny/shell-ai-tiny-Q8_0.gguf`, `…-Q4_K_M.gguf`,
`…/training/{train.jsonl,pruned.tgz,train_full.log}`.

## 4. Der Blocker: gepruntes Gemma-Vokabular + llama.cpp-GGUF

Das Modell hat das Wire-Format **gelernt** (korrekte Tool-Wahl und Werte), aber der GGUF-Tokenizer der geprunten Variante ist defekt:

```
Q: stell die lautstärke auf 30
OUT: set_volume[UNK_BYTE_0xe29681▁percent]percent=30
```

Ursache (durch llama.cpp-Quellcode verifiziert): `Gemma3Model.set_vocab()` nutzt den **SentencePiece-Pfad nur, wenn `tokenizer.model` existiert**; sonst den BPE-Pfad (`_set_vocab_gpt2`), der das SentencePiece-Leerzeichen `▁` (U+2581) als UNK-Bytes schreibt. Unser gepruntes Tokenizer-Verzeichnis hatte keine `tokenizer.model` → BPE-Pfad → kaputte Leerzeichen-Tokens.

**Folge:** alle Aktionen mit Argumenten (Leerzeichen) unparsebar; nur `chat` und `list_reminders` (kein Leerzeichen/keine Args) funktionieren. Die Gewichte selbst sind gut (siehe Benchmark).

**Fix-Versuch 2:** gepruntes `tokenizer.model` erzeugt (SP-Pfad, `tokenizer.ggml.model=llama`), aber die neu gebaute SentencePiece-Datei war nicht konsistent mit `tokenizer.json` (Token-Anzahl/IDs wichen ab) → garbled Ausgabe. Ein sauberes SP-Pruning braucht einen **id-konsistenten** Rebuild von `tokenizer.model` (Pieces **und** Scores/Types) exakt passend zu `token_map`/`tokenizer.json`.

**Fix-Versuch 3 (Full-Vocab, garantiert korrekt):** `--no-prune` ist implementiert; der Lauf wurde abgebrochen, weil ein langer `colab exec`-Aufruf nach ~42 min die Verbindung verlor („Connection was lost") und den Remote-Job mitnahm. Lehre: lange Jobs im VM per `nohup … > log &` starten und über eine Datei pollen, nicht über einen einzigen blockierenden `colab exec`.

## 5. Lokaler CPU-Benchmark (Ryzen 7 5800X3D, llama-server, 0 MB VRAM)

Alle 217 handgeschriebenen Eval-Fälle; Grammatik offline (GBNF-Recognizer) geprüft. Der Server-seitige `--grammar-file`-Modus wurde verworfen, weil llama.cpp bei diesem (kaputten) Tokensatz mit „Unexpected empty grammar stack" abbricht.

| Modell | n | semantic | grammar | p50 | p95 | Anmerkung |
|---|---|---|---|---|---|---|
| **tiny Q8_0** | 217 | **16,6 %** | 17,5 % | **22,8 ms** | 32,5 ms | Tokenizer defekt; `list_reminders` 9/10, `chat` ok |
| **tiny Q4_K_M** | 217 | 16,6 % | 17,5 % | **22,4 ms** | 31,7 ms | identisch (gleicher Tokenizer-Defekt) |
| Gemma-4-E2B Q4_0 (current) | 24 | 54,2 % | 58,3 % | **400 ms** | 418 ms | Stichprobe, volle Tool-Router-Prompt |

Per-Tool (tiny Q8): `list_reminders` 90 %, `set_volume`/`set_brightness`/`set_dnd`/`set_appearance`/`focus_window`/`open_app`/`search_files`/`start_timer` **0 %** (alle mit Leerzeichen-Args), `multi` ~0 %. Das bestätigt: *Sprach-/Task-Verständnis vorhanden, nur Token-Encoding kaputt.*

Latenz/RSS-Hinweis: p50 ~23 ms ist exzellent (Makase-Klasse); die RSS-Messung über `VmHWM` untertreibt bei mmap-Modellen (~17 MB), real ≈ Modelldatei + Overhead.

## 6. Empfehlung / nächste Schritte (Phase 2b)

1. **Schneller, garantiert korrekter Pfad:** `train_colab.py --no-prune` (Full-Vocab, 268 M) → Q4_K_M ≈ 165–175 MB, Q8 ≈ 285 MB. Tokenizer = Original → llama.cpp-Gemma-SP-Pfad korrekt. Lauf per VM-`nohup` starten.
2. **Ziel-Pfad (12k, klein):** id-konsistentes SentencePiece-`tokenizer.model` aus `token_map` erzeugen (Pieces + Scores + Special-Tokens, exakt dieselben IDs wie `tokenizer.json`), dann 5-Seed-Retrain + Konvertierung über den SP-Pfad. Danach Q8 ≈ 115 MB / Q4 ≈ 76 MB.
3. **Robuste Colab-Jobs:** lange Trainings/Konvertierung als `nohup`-Prozess im VM mit Logdatei, Status-Polling; nicht als ein blockierender `colab exec`.
4. Danach: Server-Grammatik-Modus erneut testen (sollte mit korrektem Tokenizer den „empty grammar stack" nicht mehr auslösen) und `shell-ai.py`-Integration (Multi-Action + `chat`→qwen4) erst nach grünem Benchmark.

## 7. Code-Änderungen in diesem Lauf

- `train_colab.py`: transformers-5-Kompatibilität (`BatchEncoding` aus `apply_chat_template`), `TrainingArguments`-Signaturfilter, Vokabular-Größe aus dem Tokenizer, Pre-Tokenizer-Erkennung/Patch für geprunten BPE, `--no-prune`, Kopie/Erzeugung von `tokenizer.model` für den SP-Pfad.
- `prune_vocab.py`: SentencePiece-`tokenizer.model`-Pruning (`_prune_sentencepiece_model`) ergänzt.
- `benchmark_cpu.py`: neuer reiner CPU-Benchmark (llama-server, 217 Fälle, semantic/grammar/route, p50/p95, RSS), `results/bench_*.json`.
- Keine Änderung an `MacShell/assets/shell-ai.py`, kein Push, kein Live-Neustart.

---

# Phase 2b — Full-Vocab 5-Seed-Soup (funktionierender Tokenizer)

**Ziel:** den Tokenizer-Blocker umgehen, indem **nicht geprunt** wird (`--no-prune`): Original-Gemma-Tokenizer (262.144 Tokens, SentencePiece) → llama.cpp nimmt garantiert den korrekten SP-Pfad.

## Ablauf (Colab L4, strikte Session-Hygiene)

- Fremde Session `autocorrect-strata` (Item 439, A100) **nie angefasst**; nur eigene L4-Session, am Ende gestoppt (`colab sessions` zeigt danach nur die fremde).
- Training + Soup + GGUF als **detached VM-`nohup`-Job** (`setsid`, Logdatei), per kurzem `colab exec` alle paar Minuten gepollt.
- **CU-Verbrauch Phase 2b: ≈ 60,5 CU** (849,73 → 789,26).
- Daten: `/home/leon/models/shell-ai-tiny/training/train.jsonl` (61.229 Zeilen). Für den Full-Vocab-Lauf aus Zeit-/VRAM-Gründen **jede 2. Zeile (~30.615)** und `max_len=160` (die 262k-Softmax ist ~20× teurer als beim 12k-Modell).
- 5 Seeds, Full-FT, 1 Epoche, bf16, Batch 32, Soup. Laufzeit ~55 min nach Setup.

## Feste Bugs in diesem Lauf

- `save_soup` crashte mit `--no-prune` an `os.path.join(None, ...)` → Guard ergänzt (hatte im ersten Versuch die fertig trainierten Gewichte gekostet).
- CUDA-OOM bei Full-Vocab (batch 32×256) → `PYTORCH_CUDA_ALLOC_CONF=expandable_segments`, GPU-Cleanup + `empty_cache()` je Seed, `max_len=160`.
- Colabs `transformers`-`Trainer`-Import ist sporadisch kaputt → robuster **manueller PyTorch-Trainingsloop** als Auto-Fallback; zusätzlich Force-Reinstall der transformers-Stack.

## Artefakte

`/home/leon/models/shell-ai-tiny/shell-ai-tiny-full-Q8_0.gguf` (**279 MB**),
`/home/leon/models/shell-ai-tiny/shell-ai-tiny-full-Q4_K_M.gguf` (**242 MB**),
Tokenizer `tokenizer.ggml.model = llama` (SentencePiece), `n_tokens = 262144` — **korrekt**.

## Lokaler 5800X3D CPU-Benchmark (0 MB VRAM, 217 Fälle)

Mit **und ohne** `--grammar-file` **identisch** (Grammatik-Constraint greift, Ergebnisse gleich; server-seitiges GBNF läuft mit korrektem Tokenizer ohne „empty grammar stack").

| Modell | n | grammar | route | semantic | exact | p50 | p95 | Größe |
|---|---|---|---|---|---|---|---|---|
| full-Q8_0 (grammar) | 217 | **100 %** | 87,6 % | **65,4 %** | 64,5 % | 23,7 ms | 32,8 ms | 279 MB |
| full-Q8_0 (no-grammar) | 217 | 100 % | 87,6 % | 65,4 % | 64,5 % | 24,0 ms | 32,3 ms | 279 MB |
| full-Q4_K_M (grammar) | 217 | **100 %** | 87,6 % | **65,9 %** | 65,0 % | 24,7 ms | 34,3 ms | 242 MB |
| full-Q4_K_M (no-grammar) | 217 | 100 % | 87,6 % | 65,9 % | 65,0 % | 24,6 ms | 33,7 ms | 242 MB |

Per-Tool (Q8, grammar) — **Einzelaktionen stark, chat/edge/multi schwach:**

| Kategorie | n | semantic | route |
|---|---|---|---|
| set_appearance | 14 | **100 %** | 100 % |
| open_app | 22 | **95 %** | 100 % |
| set_volume | 18 | **94 %** | 100 % |
| set_brightness | 15 | 93 % | 100 % |
| list_reminders | 10 | 90 % | 100 % |
| search_files | 16 | 75 % | 100 % |
| focus_window | 18 | 67 % | 100 % |
| start_timer | 20 | 60 % | 100 % |
| **chat_fallback** | 26 | **58 %** | 58 % |
| set_dnd | 14 | 57 % | 100 % |
| **edge/injection** | 20 | **20 %** | 20 % |
| **multi-action** | 24 | **17 %** | 100 % |

Sprachen (Q8 sem): de 78/130 (60 %), en 48/63 (76 %), mix 16/24 (67 %).

## Kernbefund & Ursache

Das Full-Vocab-Modell ist ein **solider Einzelaktions-Router** (Tool-Wahl + Args für `open_app/set_volume/set_brightness/set_appearance/list_reminders` 90–100 %), bei **~24 ms p50** auf der CPU. Zwei klare Schwächen:

1. **`chat_fallback` (58 %) und edge/injection (20 %):** das Modell löst zu oft eine Aktion aus statt `chat`. **Ursache: Datenimbalance** — im Lehrer-Promptsatz sind nur 41 chat/edge-Prompts (≈1,2 % der Zeilen), Aktionen dominieren.
2. **Multi-Action (17 %):** nur 4 Multi-Ziele im Prompt-Satz (≈0,3 % der Zeilen). Zusätzlich schneidet `max_len=160` lange Sätze inkl. Ziel ab.

## Nächste Schritte (Phase 2c, klar umrissen)

1. **Datenbalancing:** chat/edge/refusal und Multi-Action **überproportional** generieren (z. B. 15–20 % chat/edge, 20 % multi 2–3 Aktionen) — das ist der größte Hebel, nicht das Training.
2. **`max_len=256` + volle 61k** (auf A100-80 oder mit `expandable_segments`/batch 24), 1–2 Epochen; ggf. `set_dnd`/`start_timer`-Feinheiten prüfen.
3. Danach erneut 217er-Benchmark; Ziel ≥90 % semantic, `chat`/`edge` ≥90 %, Multi ≥80 %.
4. Erst dann `shell-ai.py`-Integration (Multi-Action + `chat`→qwen4) — weiterhin kein Live-Neustart in dieser Phase.
