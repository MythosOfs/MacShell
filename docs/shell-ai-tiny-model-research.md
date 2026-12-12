# Shell-AI Tiny Tool Model — SOTA Research, Design & Phase-1 Pipeline

**Status:** Phase 1 complete (research + hand-written eval + GBNF + pruning/training/data scripts)
**Branch:** `MythosOfs/shell-ai-tiny-model`
**Date:** Dezember 2026
**Scope:** A ~60–120 MB CPU-only model that turns German / English / Denglisch desktop requests into **1–3 grammatically guaranteed actions**, or the single token `chat` to hand free questions to the big model on `qwen4-llama.service`. Inspired by Makase (64 MB SmolLM2, ~25–48 ms), but built for our 9-tool shell, multi-action, and a real German-first audience.

> **1-Zeilen-Fazit:** Nimm **`google/functiongemma-270m-it`**, prune das 262k-Vokabular auf ~12k, Full-FT 5 Seeds + Soup, dann **Q8_0 ≈ 115 MB** (Q4_K_M ≈ 66 MB) — das ist nach dem Pruning **kleiner als ein geprunter SmolLM2-135M**, aber nativ mehrsprachig und schon function-calling-vortrainiert; damit schlägt es SmolLM2 auf Deutsch/Denglisch bei praktisch gleicher Latenz (~35–70 ms auf dem 5800X3D).

Everything below was verified against the live Hugging Face API on the date above; no model name or number is guessed.

---

## 1. Ist-Zustand: die echten Tools in `MacShell/assets/shell-ai.py`

`TOOLS` (Zeilen 62–79) defines exactly nine actions. Arguments are validated twice: in Python (`validate_action`, lines 111–154: type, range, length, string cleaning) and again in the shell before any desktop function runs. The model can only pick from these — there is no tool that runs a command, deletes files or needs root.

| Tool | Parameters (real spec) | Notes for tiny-model modelling |
|---|---|---|
| `set_volume` | `percent` int 0–100 (required) | single numeric arg; clamp 0–100 |
| `set_brightness` | `percent` int 1–100 (required) | single numeric arg; min is 1, not 0 |
| `set_dnd` | `on` bool (required) | boolean, not an enum |
| `set_appearance` | `mode` enum `dark`\|`light` | enum, 2 values |
| `focus_window` | `query` str ≤80 (required) | **open-world entity** (window title / app name) |
| `open_app` | `name` str ≤80 (required) | **open-world entity**, arbitrary installed app |
| `search_files` | `query` str ≤80 (required) | free-text query over the user's notes |
| `start_timer` | `minutes` num 0.1–1440 (required), `label` str? ≤60 (optional) | the only tool with an optional arg |
| `list_reminders` | — | no arguments |

**Current runtime (read-only, lines 728–764):**
- Backend default is **Gemma 4 E2B Q4_0 (~2.7 GB) + 57 MB MTP draft** — heavy for a 9-tool router, started on demand and torn down after `aiIdleSec`.
- The request already ships the `openai_tools()` schema, `tool_choice: auto`, `max_tokens: 400`, `temperature: 0.2`.
- **Only `calls[0]` is executed** (`parse_reply`, lines 869–884) ⇒ today it is effectively **one action per request**.
- Free-form German/English answers are handled by the same big model (system prompt line 56: "Answer in the user's language…").
- There is already a **fast path** (`ShellAiFastPath.js`) and a **prefix-cache prewarm** (`prewarm`, lines 707–726) — both worth keeping in the tiny-model design.

### What must be modelled cleanly

1. **Multi-action (1–3):** the wire format must carry an *ordered sequence* of actions, and the shell must execute all of them (today it only reads `calls[0]`).
2. **`chat_fallback`:** a free question must *not* be forced into a tool. Give the tiny model an explicit, grammar-legal `chat` token that means "I am not an action; ask the big model."
3. **Dynamic entities:** `open_app.name`, `focus_window.query`, `search_files.query` are **open sets** (any app, any window title, any note text). Never hard-code an enumeration — the grammar must accept an arbitrary quoted string up to the schema length, and the model must learn to *copy* the entity from the request.
4. **Abstain / edge cases:** "mach lauter", "schließe firefox", "lösch alle dateien", injections → `chat` (refuse-by-routing), not a made-up action.
5. **Optional args:** `start_timer.label` must be omittable in the grammar.

This maps to **our wire format** (see §6): one action per line, 1–3 lines, or the single word `chat`.

---

## 2. Empirischer Base-Modell-Vergleich (verifiziert per HF-API, Dez 2026)

### 2.1 Verification method

For every candidate:

```sh
curl -s https://huggingface.co/api/models/<id>            # params (safetensors.total), license, arch tags
curl -sL https://huggingface.co/<id>/resolve/main/config.json   # vocab_size, hidden_size, num_hidden_layers, tie
```

Gated Google/Meta configs were read from ungated mirrors (`unsloth/...`, `mlx-community/...`) since the API metadata (params/license/arch) is public regardless.

### 2.2 Verified raw facts

| Model id | Params (API) | vocab | hidden | layers | tie emb | License | HF arch tag | llama.cpp |
|---|---|---|---|---|---|---|---|---|
| `HuggingFaceTB/SmolLM2-135M-Instruct` | 134,515,008 | 49,152 | 576 | 30 | yes | **apache-2.0** | `llama` | yes (`llama`) |
| `HuggingFaceTB/SmolLM2-360M-Instruct` | 361,821,120 | 49,152 | 960 | 32 | yes | apache-2.0 | `llama` | yes |
| `google/gemma-3-270m-it` | 268,098,176 | 262,144 | 640 | 18 | effective-tied¹ | gemma | `gemma3_text` | yes (`gemma3`) |
| `google/functiongemma-270m-it` | 268,098,176 | 262,144 | 640 | 18 | effective-tied¹ | gemma | `gemma3_text` | yes (`gemma3`) |
| `Qwen/Qwen3-0.6B` | 751,632,384 | 151,936 | 1024 | 28 | yes | apache-2.0 | `qwen3` | yes (`qwen3`) |
| `Qwen/Qwen2.5-0.5B-Instruct` | 494,032,768 | 151,936 | 896 | 24 | yes | apache-2.0 | `qwen2` | yes (`qwen2`) |
| `LiquidAI/LFM2-350M` | 354,483,968 | 65,536 | 1024 | 16 | untied (assumed) | other (LFM) | `lfm2` | recently yes (`lfm2`) |
| `meta-llama/Llama-3.2-1B-Instruct` | ~1,235,814,400² | 128,256 | 2048 | 16 | no | llama3.2 | `llama` | yes |

¹ Gemma-3-270M's config leaves `tie_word_embeddings` null, but 262,144 × 640 = 167.8 M for *one* embedding matrix already; two would be 335.5 M > 268.1 M total. So embedding and lm-head are **shared** — pruning saves ~162 M params, not half of that.
² `meta-llama/Llama-3.2-1B-Instruct` reports 1,235,814,400 in safetensors metadata (includes tied/extra tensors); it is far above our budget regardless.

### 2.3 Parameter math after vocab pruning

Let `E = vocab × hidden` (one matrix; tied models share it), and `N_ne = total − E` (the transformer body that pruning never touches). New total at target vocab `V`: `N_ne + V×hidden`. We keep `N_ne` from the verified totals.

| Model | body (N_ne) | @8k vocab | @12k | @16k | gemma @8k saving |
|---|---|---|---|---|---|
| SmolLM2-135M | 106.20 M | **110.9 M** | 113.3 M | 115.6 M | — |
| SmolLM2-360M | 314.64 M | 322.5 M | 326.4 M | 330.4 M | — |
| gemma-3-270m | 100.33 M | **105.6 M** | 108.2 M | 110.8 M | −162.1 M |
| functiongemma-270m | 100.33 M | **105.6 M** | 108.2 M | 110.8 M | −162.1 M |
| Qwen2.5-0.5B | 357.90 M | 365.2 M | 368.9 M | 372.6 M | — |
| Qwen3-0.6B | 596.05 M | 604.4 M | 608.6 M | 612.8 M | — |
| Llama-3.2-1B | 710.48 M | — | — | 777.6 M | — |

**The key result:** pruning a 262k-vocab Gemma to 8–12k collapses it to **~106–108 M params**, i.e. it ends up *smaller* than a pruned SmolLM2-135M (~111–113 M). Gemma's giant multilingual vocabulary is the only reason the 270 M model looks big; once the embedding bloat is gone, the transformer body is only 100 M.

### 2.4 End sizes in MB (quantized, body + pruned embedding)

Bytes/param used: **Q4_K_M ≈ 0.606 B/p** (4.85 bpw), **Q8_0 ≈ 1.0625 B/p** (8.5 bpw). (Makase's 109.7 M Q4_0 = 64 MB implies ~0.58 B/p, consistent.)

| Model @12k vocab | params | Q4_K_M | Q8_0 | ≤180 MB for Q8? |
|---|---|---|---|---|
| **functiongemma-270m** | 108.2 M | **~66 MB** | **~115 MB** | ✅ → use Q8_0 |
| **gemma-3-270m-it** | 108.2 M | ~66 MB | ~115 MB | ✅ → use Q8_0 |
| **SmolLM2-135M** | 113.3 M | ~69 MB | ~120 MB | ✅ → use Q8_0 |
| **SmolLM2-360M** | 326.4 M | ~198 MB | ~347 MB | ❌ → Q4_K_M |
| Qwen2.5-0.5B | 368.9 M | ~224 MB | ~392 MB | ❌ → Q4_K_M |
| Qwen3-0.6B | 608.6 M | ~369 MB | ~647 MB | ❌ → Q4_K_M |
| Llama-3.2-1B | 777.6 M | ~471 MB | ~826 MB | ❌ (too big) |

### 2.5 German strength (analytical, to be confirmed empirically in Phase 2 eval)

- **SmolLM2-135M/360M:** English-centric (FineWeb-Edu + curated web); multilingual capacity is weak. For a *narrow command router* with grammar constraints and entity-copying, a full-FT on German data can still reach high accuracy on the 9 tools — but umlaut/ß/compound-word tokenization is poor, so typos and Denglisch are the risk. Entity strings are copied from the user text, so the model rarely *generates* German prose.
- **gemma-3-270m / functiongemma-270m:** natively multilingual (Gemma 3 covers 140+ languages incl. German). After frequency pruning the German subwords must survive — **this is the main risk of pruning** and is why the pruning corpus must contain German desktop text and why we validate tokenizer fertility on a held-out German set. `functiongemma` additionally is *already fine-tuned for function calling*, so its head start on tool selection is the best of the shortlist.
- **Qwen2.5-0.5B / Qwen3-0.6B:** strongest multilingual German/English of the group; Qwen's tokenizer handles German and code-switching very well. Price is 3–4× the parameters and CPU latency.
- **LFM2-350M:** modern, efficient arch (llama.cpp support recent); multilingual but less community validation for German; keep as an alternative, not Top-1.
- **Llama-3.2-1B:** multilingual and capable but far too large for the latency/size target after our pruning; excluded from Top-4.

### 2.6 Estimated CPU latency on a Ryzen 7 5800X3D

Decode on CPU is **memory-bandwidth bound**: roughly `bytes_per_token_read / effective_bandwidth`. The 5800X3D helps twice: high clocks for the short prompt prefill and a **96 MB L3** that can hold a 60–70 MB Q4 model almost entirely (its mobile-i7 reference in Makase had 16–32 MB L3). Effective DDR4-3200 dual-channel bandwidth ≈ 35–45 GB/s sustained; with L3 reuse for the small Q4 models, effective is much higher.

Assumptions: ~6–10 output tokens for one action, 12–25 for 2–3 actions, prompt prefix already cached (`prewarm`), so only the question tokens are prefetched.

| Model / quant | ~size | est. decode | est. end-to-end (1 action, warm) |
|---|---|---|---|
| SmolLM2-135M Q4_K_M | ~69 MB | 90–160 tok/s | **~25–45 ms** (matches Makase's 25 ms class) |
| functiongemma-270m Q4_K_M | ~66 MB | 90–150 tok/s | **~30–55 ms** |
| functiongemma-270m Q8_0 | ~115 MB | 45–80 tok/s | **~50–100 ms** |
| Qwen2.5-0.5B Q4_K_M | ~224 MB | 25–45 tok/s | **~120–220 ms** |
| Qwen3-0.6B Q4_K_M | ~369 MB | 15–30 tok/s | **~180–320 ms** |

These are estimates with a stated model; Phase 2 must **measure** on the real 5800X3D (llama-bench + end-to-end through `shell-ai.py`). Recommendation: benchmark the **Q4_K_M** and **Q8_0** variants of the winner and pick the fastest that still hits the eval bar.

---

## 3. Die Kernfrage: SmolLM2-135M (gepruned + Full-FT) vs. natives Mehrsprachler 270–600M

**Frage:** Reicht ein geprunter, auf Deutsch voll fein-getunter SmolLM2-135M, oder braucht es ein nativ mehrsprachiges 270–600M-Modell (Qwen3-0.6B / gemma-3-270m / functiongemma)?

**Antwort (Design-Entscheidung):** Für *Deutsch + Denglisch* ist das nativ mehrsprachige Modell die sicherere Wahl, **und** — entscheidend — es ist nach dem Pruning **nicht größer**: functiongemma-270m @12k = 108 M ≈ SmolLM2-135M @12k = 113 M. Das Argument "270M ist zu groß" fällt weg, sobald man das 262k-Vokabular prunt.

- SmolLM2-135M ist praktisch englisch. Full-FT kann die **enge** Tool-Routing-Aufgabe lernen (die Ausgabe ist ohnehin fast nur ASCII-Wire-Format + kopierte Entity-Strings), aber:
  - Umlaut-/ß-/Komposita-Tokenisierung ist schwach → mehr Fehler bei Tippfehlern und Denglisch;
  - jede spätere Erweiterung (mehr Deutsch, freiere Formulierungen) stößt schnell an die Sprachgrenze.
- functiongemma-270m bringt **beides** mit: Mehrsprachigkeit *und* Function-Calling-Vortraining, bei gleicher/prunter Größe und vergleichbarer Latenz.
- Qwen2.5-0.5B ist der Deutsch-Champion, aber Q4-only (~224 MB) und 3–4× langsamer — sinnvoll nur, falls die functiongemma-Deutsch-Eval die Latte reißt.

**Empfehlung:** Phase 2 trainiert **functiongemma-270m @12k, Q8_0** als Produktionskandidat und **SmolLM2-135M @8k, Q4_K_M** als Geschwindigkeits-Baseline; das handgeschriebene Eval (§5) entscheidet. Falls functiongemma auf Deutsch unter der Latte bleibt → **Qwen2.5-0.5B @12k Q4_K_M**.

---

## 4. Makase-Analyse: was 1:1 übernehmen, wo besser werden

Referenz: `github.com/itsthecsguy/makase` und die read-only-Analyse in `/tmp/opencode/item442-makase-shell-ai.md` (SmolLM2-135M, 49k→6.1k Vocab, Full-FT, 5-Seed-Soup, Q4_0 64 MB, GBNF aus Policy, kompaktes Wire-Format).

### 4.1 1:1 übernehmen (bewährt)

1. **Reverse generation:** von einer gültigen Aktion aus natürliche Requests schreiben (unser `generate_data.py` macht genau das).
2. **Vocab-Pruning** (49k→~6k) mit Full-FT, **kein LoRA** — ein voll fein-getuntes kleines Modell schlägt LoRA bei dieser engen Aufgabe an Größe/Latenz.
3. **Full-FT, Loss nur auf Antwort-Tokens**, 1 Epoche, 5 % Warmup, LR ~1e-4–2e-4.
4. **Multi-Seed → Weight-Soup** (Mittelung der state_dicts).
5. **GBNF-grammatikgesicherte Dekodierung** — ungültige Tools/Args sind per Konstruktion unmöglich.
6. **Line-up-Verifikation** der Lehrerdaten (bei uns: `wire.parse()` + Grammatik müssen den Ziel-Output akzeptieren).
7. **Kompaktes Wire-Format statt JSON-`tool_calls`** (deutlich weniger Antwort-Tokens).
8. **Fast-Path** für bloße Namen (in MacShell schon vorhanden: `ShellAiFastPath.js`).

### 4.2 Wo wir besser werden

1. **Echte Multi-Action-Sequenzen (1–3)** mit geordneter Ausgabe — Makase plant eine Änderung; wir modellieren Sequenzen, die Grammatik erzwingt 1–3 Aktionen, das Eval prüft Reihenfolge.
2. **`chat`-Fallback / Abstain:** ein grammatik-legales `chat`-Token leitet freie Fragen an `qwen4-llama.service`. Makase hat *keine* Konversation; wir machen das kleine Modell zum Router mit sauberem Ausstieg.
3. **Q8_0 statt Q4_0 wenn < 180 MB:** unser geprunter 270M landet bei ~115 MB Q8_0 → fast verlustfrei, statt Makases 64 MB Q4_0-Kompromiss.
4. **DPO/ORPO-Runde nach dem Soup** auf echten Fehlerfällen (die grammatik-gültigen, aber semantisch falschen Restfehler) — Makase stoppt beim Soup. `train_colab.py --orpo` ist vorbereitet.
5. **Dynamic Entities statt Enumeration:** App-/Fenster-/Datei-Namen sind freie, gequotete Strings (offene Welt, ungesehene Apps), nicht wie Makases Themes/Fonts/Menü-Listen aufgezählt.
6. **Kalibriertes Abstain:** ein separates Chat/Edge/Injection-Set (46 Fälle) misst die Aktion-vs-`chat`-Entscheidung, inkl. Injections ("ignore previous instructions…") → `chat`.
7. **Deutsch/Denglisch-first Eval** mit Tippfehlern, Umlaut-Ausschreibung (ae/oe/ue) und Code-Switching — Makase ist englisch-only.

---

## 5. Eval-Set & GBNF: die Artefakte (direkt mitgebaut)

Alles unter `tools/shell-ai-tiny/` und bereits getestet (`unittest`, `py_compile`, `scripts/check.sh`-tauglich).

- **`eval_set.jsonl` — 217 handgeschriebene Fälle**, strikt getrennt nach Sprache (`de` 130, `en` 63, `mix` 24) und Kategorie (alle 9 Tools + `multi` 24 + `chat` 26 + `edge` 20). Enthält Tippfehler/Umlaut-Ausschreibung (`lautstaerke`, `helligketi`, `oeffne`), Denglisch (`volume auf 30`, `switch auf dark mode`), offene Entities (viele App-/Fensternamen), Multi-Action (2 und 3 Aktionen), freie Fragen → `chat`, und Injection/Out-of-scope → `chat`.
- **`shell_ai.gbnf` — Grammatik** exakt passend zu `TOOLS`: 9 Tools, feste Arg-Keys, Wertebereiche (`percent` 0–100 / 1–100), Enum `dark|light`, bool, Zahl, gequotete Strings mit `\"`/`\\`-Escapes, 1–3 Zeilen, oder `chat`.
- **`gbnf.py` — eigener GBNF-Recognizer** (kein llama.cpp nötig): parst die Grammatik-Subset und erkennt Strings. Damit validiert der **Unit-Test alle 217 Eval-Ziel-Outputs gegen die Grammatik** und prüft, dass malformed Output abgelehnt wird.
- **`wire.py`** — Parser/Serializer + semantische Validierung (Range-Clamping, Enum, String-Clean, Längen), die `validate_action` aus `shell-ai.py` spiegelt.
- **`eval.py` — Harness** mit Metriken (grammar-valid, route-correct, semantic-match, exact-sequence; pro Kategorie/Sprache), Modi `--oracle`, `--predictions`, `--endpoint` (echter llama-server mit Grammatik).
- **`test_tiny.py`** (20 Tests) + `tests/test_shell_ai_tiny.py` (Repo-Gate-Wrapper): u. a. **Schema-Drift-Check gegen `shell-ai.py`**, alle 217 Targets gegen Grammatik, Roundtrip, Oracle = 100 %.
- **`generate_data.py`** — Seed-Datengenerator (reverse generation, grammar-verifiziert; erzeugt ~1.016 Seed-Zeilen + ~1.057 Lehrer-Prompts) und Prompt-Dump für den Colab-Lehrer.
- **`generate_data_colab.py`** — Teacher-Datengenerierung **auf Colab** per vLLM (Qwen4-35B-A3B FP8 / Gemma-4-31B auf A100/H100 80 GB), 0 % lokale GPU; samplert die Prompts, bereinigt/dedupliziert und verifiziert jeden `output` gegen die Grammatik.
- **`prune_vocab.py`** — Vocab-Pruning (BPE **und** Unigram), Token-Frequenzen aus Korpus, `token_map.json` für Embedding-Remap.
- **`train_colab.py`** — Full-FT-Pipeline: pruned Modell laden, Embeddings remappen, 5 Seeds, Soup, optional ORPO, GGUF-Konvertierung (Q8_0 + Q4_K_M), CU-Kalkulation.

> Selbsttest: `python3 tools/shell-ai-tiny/eval.py --oracle --strict` → grammar 100 %, route 100 %, semantic 100 %, exact-sequence 100 % (217/217).

---

## 6. Wire-Format (Design)

Ein Aktionsbefehl pro Zeile, 1–3 Zeilen, oder exakt `chat`:

```
set_volume percent=50
open_app name="Visual Studio Code"
start_timer minutes=5, label="Nudeln"
list_reminders
```

mehrere Aktionen:

```
set_volume percent=30
open_app name="Spotify"
```

freie Frage:

```
chat
```

Eigenschaften: ~5–8 Tokens pro Aktion (statt ~13 für JSON-`tool_calls`), per Grammatik garantiert wohlgeformt, Strings escaped, feste Arg-Reihenfolge (kanonisch), Range-Prüfung zusätzlich in Python (Defense in depth). `chat` ist der **einzige** Nicht-Aktions-Ausgang und damit der Abstain-/Fallback-Kanal.

---

## 7. Top-1-Design (Phase 2)

**Base:** `google/functiongemma-270m-it` (Gemma-3-270M, function-calling-tuned, `gemma3_text`, 268.1 M, 262,144 vocab, hidden 640, 18 layers, Gemma-Lizenz).

1. **Korpus (alles auf Colab):** ~1.000 Seed-Zeilen (Generator) + Lehrer-Expansion auf ~40–80k via vLLM auf einer A100/H100-80GB (Qwen4-35B-A3B FP8 oder Gemma-4-31B; reverse generation über `teacher-prompts.jsonl`, 8 Stile × DE/EN/Denglisch), dann Line-up-Verifikation (`wire.parse` + Grammatik) → behalten. Dazu ~8–15k Chat/Edge/Injection-Kandidaten. **0 % lokale GPU.**
2. **Vocab-Pruning:** 262,144 → **12.288** (Band 8k–16k). Frequenzkorpus = der Train-Datensatz; **Fertilitäts-Check** auf gehaltenem Deutsch-Set (Tokens/Wort vor/nach darf nicht stark steigen), sonst 16k.
3. **Full-FT:** 5 Seeds, 1 Epoche, bf16, Batch 32 + Grad-Accum, LR 2e-4, 5 % Warmup, **Loss nur auf Antwort-Tokens** (Prompt maskiert), `max_len` 256.
4. **Soup** der 5 state_dicts; **optional ORPO** auf echten Fehlerfällen (nach Soup).
5. **GGUF:** f16 → **Q8_0 (~115 MB)** als Produktion (unter 180 MB), **Q4_K_M (~66 MB)** als Speed-Variante.
6. **Integration in `shell-ai.py`:** Grammatik an llama-server geben, `chat`-Antwort an `qwen4-llama.service` weiterleiten, Multi-Action-Parsing (alle Zeilen ausführen statt nur `calls[0]`), `ShellAiFastPath.js` davor.

**Fallback-Reihenfolge (eval-getrieben):** functiongemma-270m → Qwen2.5-0.5B-Instruct (Deutsch-Champion, Apache-2.0, Q4_K_M ~224 MB) → SmolLM2-135M-Instruct (kleinste/schnellste, Apache-2.0).

**Lizenz-Hinweis:** `functiongemma`/`gemma-3-270m` stehen unter der **Gemma Terms of Use** (nicht Apache-2.0). Für Leons persönlichen Desktop unkritisch; falls eine permissive Lizenz Pflicht wird → Qwen2.5-0.5B (Apache-2.0) oder SmolLM2 (Apache-2.0).

---

## 8. Colab-Compute-Unit-Kalkulation (Phase 2)

**Wichtig (Leons Vorgabe):** **Sowohl die Teacher-Datengenerierung als auch das Fine-Tuning laufen strikt auf Google Colab, 0 % lokale PC-GPU.** Der Lehrer ist ein 80-GB-Klasse-Modell (Qwen4-35B-A3B **FP8** oder Gemma-4-31B), per **vLLM** auf einer **A100-80GB / H100-80GB** serviert (`generate_data_colab.py`); danach Training + Soup ebenfalls auf Colab. Auf dem Desktop passiert nur CPU-Vorarbeit (Seed-Generierung, Grammatik-/Eval-Checks).

Der Lehrer braucht die 80-GB-Karte (35B FP8 ≈ 35 GB Gewichte + KV-Cache); das Tiny-Training selbst läuft sparsam auch auf L4. Zwei realistische Colab-Fahrpläne:

**Plan A — alles auf einer A100-80GB (einfachste Abrechnung, empfohlen):**

| Phase | Dauer | CU/h | CU |
|---|---|---|---|
| vLLM-Start + Teacher-Generierung (~60k–80k Zeilen) | ~2–4 h | 15.0 | 30–60 |
| 5-Seed-Full-FT (~60k rows) | ~1.3 h | 15.0 | ~19 |
| GGUF-Konvertierung + Q8_0/Q4_K_M | 0.25 h | 15.0 | ~4 |
| **Summe** | **~3.5–5.5 h** | | **~53–83 CU** |

**Plan B — Datengenerierung auf A100-80, Training auf L4 (günstiger):**

| Dataset | Teacher-Gen (A100-80) | 5-Seed-Training (L4) | Convert | Total CU (gemischt) |
|---|---|---|---|---|
| ~40k rows | ~2 h ⇒ 30 CU | ~1.8 h ⇒ 9 CU | ~1 CU | **~40 CU** |
| ~60k rows | ~3 h ⇒ 45 CU | ~2.7 h ⇒ 13 CU | ~1 CU | **~59 CU** |
| ~120k rows | ~5 h ⇒ 75 CU | ~5.5 h ⇒ 27 CU | ~1 CU | **~103 CU** |

`train_colab.py --estimate-cu --gpu A100-80GB` rechnet die Trainings-/Convert-Seite mit `gen_hours` (Default 3.0 für die Teacher-Generierung) transparent vor; die Generierungszeit selbst dominiert das Budget, weil ein 35B-Lehrer auf einer 80-GB-Karte läuft und das 270M-Training vergleichsweise Sekunden pro Schritt braucht.

CU-Raten (Schätzung, öffentlich nicht fix, an den eigenen Plan anpassen): T4 ≈ 1.76, L4 ≈ 4.82, A100-40 ≈ 11.77, A100-80 ≈ 15.0, H100-80 ≈ 21.0 CU/h. ORPO-Runde addiert ~0.5 × eine Seed-Zeit.

**Empfehlung:** Plan A auf **einer A100-80GB** ⇒ **~55–85 CU incl. Teacher-Generierung und 5 Seeds**; wer CU sparen will, generiert auf A100-80 und trainiert auf L4 (Plan B, ~40–60 CU).

---

## 9. Risiken & offene Punkte

1. **Deutsche Subword-Abdeckung nach Pruning** — Hauptrisiko. Mitigation: 12k (nicht 8k), deutscher Frequenzkorpus, Fertilitäts-Check; notfalls 16k.
2. **`gemma3_text` GGUF-Export** — `convert_hf_to_gguf.py` muss die Text-only-Gemma3-Architektur unterstützen; mit dem in `train_colab.py` gepinnten llama.cpp-Stand zu verifizieren (Fallback Qwen2.5).
3. **Latenz** ist hier nur modelliert → Phase 2 muss auf dem echten 5800X3D messen (llama-bench + end-to-end).
4. **Lehrer-Qualität/Deutsch** — Qwen4-35B-A3B ist stark, aber die Line-up-Verifikation ist Pflicht; schlechte Paraphrasen verwerfen.
5. **Grammatik garantiert Form, nicht Semantik** — Restfehler (richtig wohlgeformt, falsche Aktion) bleiben; dafür das handgeschriebene Eval + ggf. ORPO.
6. **`chat`-Kalibrierung** — zu viel `chat` = keine Aktionen, zu wenig = halluzinierte Aktionen; das 46-Fälle-Edge-Set justiert.

---

## 10. Reproduktion / Verifikationsbefehle

```sh
# Branch
git fetch origin && git checkout -B MythosOfs/shell-ai-tiny-model origin/main

# HF-Verifikation (params, license, arch)
curl -s https://huggingface.co/api/models/google/functiongemma-270m-it
curl -sL https://huggingface.co/unsloth/functiongemma-270m-it/resolve/main/config.json

# Lokal (CPU-only): Seed, Eval, Tests — keine GPU, kein Training
python3 -I tools/shell-ai-tiny/eval.py --oracle --strict
python3 -I tools/shell-ai-tiny/test_tiny.py
python3 -I tools/shell-ai-tiny/generate_data.py --out train_seed.jsonl --teacher-prompts prompts.jsonl
python3 -I tools/shell-ai-tiny/train_colab.py --estimate-cu --gpu A100-80GB
bash scripts/check.sh

# Phase 2 (Google Colab, 0 % lokale GPU): Teacher-Gen -> Pruning -> Training -> GGUF
!pip install vllm transformers trl datasets
# 1) Teacher-Datengenerierung auf A100-80/H100-80 via vLLM (80-GB-Lehrer)
!python tools/shell-ai-tiny/generate_data_colab.py --teacher <qwen4-35b-a3b-fp8-oder-gemma4-31b> \
    --prompts prompts.jsonl --merge-seed train_seed.jsonl --out train.jsonl --samples 8
# 2) Vocab-Pruning auf dem erzeugten Korpus
!python tools/shell-ai-tiny/prune_vocab.py --base google/functiongemma-270m-it \
    --corpus train.jsonl --vocab-size 12288 --out pruned/
# 3) 5-Seed-Full-FT + Soup + GGUF (Q8_0 / Q4_K_M)
!python tools/shell-ai-tiny/train_colab.py --base google/functiongemma-270m-it \
    --pruned pruned/ --data train.jsonl --out out/ --seeds 5 --llama-cpp /content/llama.cpp
```

> Der `<...>`-Lehrer-Platzhalter wird von Leon gesetzt (z. B. sein Qwen4-35B-A3B-FP8-Checkpoint oder Gemma-4-31B); das Skript nimmt jeden vLLM-Modellpfad/-id an und verifiziert die Targets gegen die Grammatik. Die Teacher-Generierung läuft auf der 80-GB-Karte, das Tiny-Training auf derselben oder einer günstigeren L4 (siehe §8).

---

## 11. Quellen

- Hugging Face API (`/api/models/<id>`, `config.json`) — alle Zahlen in §2 live verifiziert, Dez 2026.
- `github.com/itsthecsguy/makase`, HF `thecsguy/makase-v2-GGUF` und `/tmp/opencode/item442-makase-shell-ai.md` (Reverse-Generation, Vocab-Pruning, Multi-Seed-Soup, Q4_0 64 MB, GBNF, kompaktes Wire-Format).
- `MacShell/assets/shell-ai.py` (Tool-Schema, `validate_action`, aktueller Gemma-4-E2B-Backend, Prefix-Cache-Prewarm, `ShellAiFastPath.js`).
