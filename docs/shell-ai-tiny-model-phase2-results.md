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
