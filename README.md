<p align="center">
  <img src="assets/banner.svg" alt="Cassette — Download, run, fine-tune, and serve language models directly from an external drive on Apple Silicon" width="100%">
</p>

<p align="center">
  <a href="https://github.com/recluse-studio/cassette/releases/tag/v0.1.0"><img src="https://img.shields.io/badge/release-v0.1.0-f59e0b?style=flat-square" alt="Release v0.1.0"></a>
  <a href="LICENSE"><img src="https://img.shields.io/badge/license-Apache--2.0-1e293b?style=flat-square" alt="Apache-2.0 License"></a>
  <img src="https://img.shields.io/badge/python-3.13-3b82f6?style=flat-square" alt="Python 3.13">
  <img src="https://img.shields.io/badge/runtime-Apple%20Silicon%20%C2%B7%20MLX%200.31-10b981?style=flat-square" alt="Apple Silicon MLX">
  <a href="paper/cassette.pdf"><img src="https://img.shields.io/badge/paper-PDF%20%26%20Markdown-ef4444?style=flat-square" alt="Research Paper"></a>
</p>

**Cassette** downloads a language model from Ollama straight onto an external APFS drive on an Apple Silicon Mac, runs it directly from that drive, fine-tunes it where it sits, and serves the trained result back to the real `ollama` client. **Nothing model-sized is ever written to the Mac's internal disk.**

It is a single Python 3.13 `asyncio` process built on [MLX](https://github.com/ml-explore/mlx) and the Python standard library—no background daemon, no database server, no web framework, and no custom numerical kernels.

---

## Why Cassette?

Fine-tuning small language models on a laptop is routine, yet the state around the arithmetic is usually fragile: models live in internal-disk caches under mutable names, checkpoints are written sporadically to ordinary files, crashes lose work or corrupt state, and trained adapters reference their base model only by a string in a config file.

Cassette treats an external drive (**the cartridge**) as the sole durable home of a model's entire lifecycle:

| Guarantee | How Cassette enforces it |
|---|---|
| **Zero internal-disk model writes** | Downloads, GGUF weights, datasets, training checkpoints, and published child models live exclusively on the selected external APFS volume. Verified by scanning `/Users`, `/private/var`, and `/tmp` after full runs. |
| **Every byte verified on read** | Every stored object is content-addressed by its **BLAKE3** digest (and transfer chunks verified by resumable **SHA-256**). Silent corruption or truncation raises a typed error—never a silent fallback. |
| **Crash-safe, bit-identical resume** | Every training update commits in a fixed durable order: `write → readback hash → F_FULLFSYNC → root → atomic pointer → F_FULLFSYNC`. Killing a run mid-training with `Ctrl-C` and resuming produces adapter weights **bit-for-bit identical** to an unbroken run. |
| **Cryptographic lineage roots** | Each trained model is published as a new immutable content-addressed root whose parent is the exact base-model root. Changing a single byte of the base model or adapter changes its identity. |

---

## What works

All numbers below were measured on a **MacBook Air (M4, 24 GB)** with a **5 TB LaCie Rugged USB-C drive** using full-precision (`F16`) SmolLM models downloaded from the Ollama registry and fine-tuned with LoRA (rank 8, last 4 FFN-down layers, 1,000 SGD updates over 250 [Dolly 15k](https://github.com/databrickslabs/dolly) instruction examples, evaluated on 50 held-out examples). Full machine receipts live in [`evidence/stage1/`](evidence/stage1/), [`evidence/stage2/`](evidence/stage2/), and [`evidence/stage3/`](evidence/stage3/).

### 1. Held-out loss across three model sizes

| Model | Base loss | Trained loss | Mean change | 95% bootstrap upper bound | Examples improved |
|---|---:|---:|---:|---:|---:|
| `smollm:135m-instruct-v0.2-fp16` | 2.986 | **2.415** | -0.571 | -0.4674 | 50 / 50 |
| `smollm:360m-instruct-v0.2-fp16` | 2.898 | **2.192** | -0.706 | -0.5788 | 49 / 50 |
| `smollm:1.7b-instruct-v0.2-fp16` | 2.575 | **2.005** | -0.570 | -0.4749 | 50 / 50 |

### 2. Agreement with an independent in-memory baseline (`mlx-lm`) & cost of durability

| Model | Drive loss | In-memory loss (`mlx-lm`) | Drive time | Memory time | Slowdown | GGUF size | Training bytes written |
|---|---:|---:|---:|---:|---:|---:|---:|
| `smollm:135m-instruct-v0.2-fp16` | 2.415 | 2.415 | 3,283 s | 80.2 s | 41x | 271 MB | 589 MB |
| `smollm:360m-instruct-v0.2-fp16` | 2.192 | 2.192 | 4,615 s | 187.1 s | 25x | 726 MB | 869 MB |
| `smollm:1.7b-instruct-v0.2-fp16` | 2.005 | 2.005 | 7,177 s | 460.7 s | 16x | 3.42 GB | 2.15 GB |

- **Baseline agreement:** Cassette matches an independent `mlx-lm 0.32.2` in-memory implementation to within **`1.8e-5`** per held-out example.
- **Bit-identical interrupt & resume:** Every model was killed with `SIGINT` at update ~500 of 1,000 and resumed; all three finished with identical SHA-256 adapter digests (`1af2024b…00aa`, `de2e9da9…2efa`, `07918f5d…e5b8`).
- **Why the 16x–41x slowdown:** The LaCie Rugged is a spinning hard disk whose forced `F_FULLFSYNC` flush takes a median **1.44 s** inside a cartridge image. Because Cassette commits durably after every update, flush latency dominates on HDDs (and shrinks as per-step compute grows from 135M to 1.7B).

---

## Architecture

Cassette enforces strict downward layering and sibling isolation—verified mechanically on every commit by [`tools/ledger.py`](tools/ledger.py):

```mermaid
flowchart TB
    CLI["cli.py · JSON-line CLI"] --> Broker["L3 · broker.py<br/>Operation state machine &amp; scheduler"]
    Ollama["Ollama Client<br/>(OLLAMA_HOST)"] --> Adapters["L3 · adapters/<br/>Thin local HTTP shim"]
    Adapters --> Broker

    Broker --> Sources["L2 · sources.py<br/>Ollama registry &amp; resumable SHA-256"]
    Broker --> Compiler["L2 · compiler.py<br/>Execution plans &amp; certificates"]
    Broker --> Pager["L2 · pager.py<br/>GGUF execution · MLX"]
    Broker --> Trainer["L2 · trainer.py<br/>LoRA autograd &amp; checkpointing · MLX"]

    Sources --> Store["L1 · store.py<br/>Content-addressed BLAKE3 store · Transactions · F_FULLFSYNC"]
    Compiler --> Store
    Pager --> Store
    Trainer --> Store

    Store --> Primitives["L0 · errors.py &amp; schema/ (generated JSON schemas &amp; dispatch tables)"]
    Store --> Drive[("External APFS Drive<br/>Immutable roots · Lineage · Zero internal-disk model bytes")]
```

- **Sibling law:** L2 modules (`sources.py`, `compiler.py`, `pager.py`, `trainer.py`) never import each other; every cross-component handoff passes through durable committed objects in `store.py` or broker-dispatched operations.
- **Runtime confinement:** `mlx` is imported only in `pager.py` and `trainer.py`.
- **One-writer law:** `store.py` grants all cartridge paths and extents; every on-disk object type has one sole writer module.

---

## Quick start

### Prerequisites

- **Apple Silicon Mac** (M1–M4) running macOS
- **[`uv`](https://docs.astral.sh/uv/)** (`curl -LsSf https://astral.sh/uv/install.sh | sh`) and **Git**
- **[Ollama](https://ollama.com/download)** installed (for `cassette serve`)
- An **external drive formatted as APFS** with at least **1 GB free** (more for 360M / 1.7B models)

> Each `cassette` command prints one JSON line. Every `*_ID` placeholder below is the `operation_id` field from the preceding command's JSON output. Replace `MyDrive` with your drive's name under `/Volumes`.

### 1. Install

```bash
git clone https://github.com/recluse-studio/cassette.git
cd cassette
uv sync --frozen
source .venv/bin/activate
```

### 2. Connect to Ollama & select a model

```bash
cassette connect --source ollama --public
cassette select-model --connection CONNECTION_ID --model smollm:135m-instruct-v0.2-fp16
```

### 3. Select your external drive

```bash
cassette drives
cassette select-drive --volume VOLUME_UUID
```

### 4. Download directly to the drive (with physical remount verification)

The first `go` qualifies the drive and pauses with exit code `2`, printing `DOWNLOAD_ID`. Run `watch-remount`, physically unplug and replug your drive, then re-run `go` with the same `--key`. If interrupted, re-running `go` with the same key resumes from the last verified checkpoint.

```bash
cassette go --source-selection MODEL_ID --drive-selection DRIVE_ID --key my-download
cassette watch-remount DOWNLOAD_ID
cassette go --source-selection MODEL_ID --drive-selection DRIVE_ID --key my-download
```

### 5. Prepare & run inference directly from the drive

```bash
cassette prepare --source-selection MODEL_ID --drive-selection DRIVE_ID --acquisition DOWNLOAD_ID
cassette ask --drive-selection DRIVE_ID --prompt "What is the capital of France?"
```

### 6. Fine-tune on the drive (crash-safe & resumable)

Download the Dolly 15k dataset (CC BY-SA 3.0) onto the external drive and run adapter fine-tuning. A 25-example run takes ~6 minutes on an M4 MacBook Air (`--examples 250` takes ~1 hour on a spinning HDD). Press `Ctrl-C` at any time and re-run the exact same command with the same `--key` to resume with bit-identical results.

```bash
curl -fL -o /Volumes/MyDrive/dolly.jsonl \
  https://raw.githubusercontent.com/databrickslabs/dolly/2305eb7f2f4b3beb2379f34c6addf335b46c4b43/data/databricks-dolly-15k.jsonl

cassette train \
  --drive-selection DRIVE_ID \
  --dataset /Volumes/MyDrive/dolly.jsonl \
  --examples 25 \
  --key my-training
```

*(Note: the default learning rate is `0.3` for stability across datasets. The measured 250-example runs in the paper used `1.0`; a 25-example run changes model weights modestly, so surface answers may look similar until more updates are run.)*

### 7. Serve the trained model to the real Ollama client

Start Cassette's local Ollama-compatible listener in one terminal:

```bash
cassette serve --drive-selection DRIVE_ID --client ollama --port 11500 --name smollm-trained
```

In a second terminal, query it with the real `ollama` binary:

```bash
OLLAMA_HOST=127.0.0.1:11500 ollama run smollm-trained "What is the capital of France?"
```

---

## CLI Reference

| Command | Description |
|---|---|
| `cassette models` | Search a model source without downloading model bytes. |
| `cassette connect` | Connect with public access, a masked read token, or an existing Ollama login. |
| `cassette select-model` | Freeze a model revision and recheck source access. |
| `cassette select-dataset` | Freeze exact dataset files without reading their payload. |
| `cassette drives` | List mounted APFS drives and observed access. |
| `cassette select-drive` | Select a drive and record existing content Cassette must preserve. |
| `cassette qualify` | Measure the selected download path without transferring payload bytes. |
| `cassette headers` | Save and inspect qualified source headers without downloading tensors. |
| `cassette go` | Start or resume a verified download directly onto the selected drive. |
| `cassette watch-remount` | Wait for physical drive reconnection and verify durable identity. |
| `cassette qualify-composition` | Measure byte preparation from a verified download on its drive. |
| `cassette prepare` | Publish the selected model on the drive so it can be run or trained. |
| `cassette ask` | Prompt the drive-resident model directly from the CLI. |
| `cassette train` | Fine-tune the drive-resident model with LoRA; re-running with the same `--key` resumes. |
| `cassette serve` | Serve the drive-resident model to a local client (Ollama) on `127.0.0.1`. |
| `cassette status` | Inspect the durable record of any recorded operation. |

---

## What is not included

We publish what did *not* work and what is out of scope alongside what did. Full measurements are in [`paper/failures.md`](paper/failures.md).

- **Models larger than RAM (withdrawn):** An earlier compiled-weight path intended to run models larger than memory was measured on a real 160M model at 134 s per 2×2 block (**9,535 days** projected for one matrix) while saving zero bytes. It was withdrawn; every verified result in v0.1.0 uses small SmolLM models that fit in memory.
- **Fast saves on a spinning disk:** On a spinning USB-C HDD, a single `F_FULLFSYNC` flush inside a cartridge image takes 1.44 s (median). Training works reliably because it commits once per update, but speed on a spinning disk is not reported as working.
- **Clients other than Ollama & hosted services:** Only **Ollama** (registry downloads + local client serving) is proved end-to-end for v0.1.0. Adapters for **Codex**, **OpenClaw**, **Hermes**, and custom clients exist in the codebase, as does Hugging Face download support, but none was proved end-to-end for this release. **Tinker** and other hosted training services are not included.
- **CLI training modes beyond LoRA SFT:** `cassette train` exposes LoRA supervised fine-tuning. Preference training (DPO) and continued pretraining exist in `trainer.py` but do not yet have `cassette` CLI subcommands.

---

## Research Paper & Citation

The full technical paper—covering system design, mathematical definitions, three-size results, `mlx-lm` baseline comparison, and failure analyses—is included directly in this repository:

- **Paper (PDF):** [`paper/cassette.pdf`](paper/cassette.pdf)
- **Paper (Markdown):** [`paper/cassette.md`](paper/cassette.md)
- **Failure report:** [`paper/failures.md`](paper/failures.md)
- **Raw stage evidence:** [`evidence/stage1/`](evidence/stage1/), [`evidence/stage2/`](evidence/stage2/), [`evidence/stage3/`](evidence/stage3/), [`evidence/stage4/`](evidence/stage4/)

If you use Cassette or cite its measurements (see also [`CITATION.cff`](CITATION.cff)):

```bibtex
@software{wiberg2026cassette,
  author  = {Wiberg, Drew},
  title   = {Cassette: Training a Language Model Where It Sits on an External Drive, with Every Byte Verified},
  year    = {2026},
  version = {0.1.0},
  url     = {https://github.com/recluse-studio/cassette},
  license = {Apache-2.0}
}
```

---

## Repository Map & Documentation

| Path | Role |
|---|---|
| `store.py` | Content-addressed BLAKE3 storage, crash-safe transactions, integrity, cartridge lifecycle (L1). |
| `sources.py`, `compiler.py`, `pager.py`, `trainer.py` | Acquisition, planning, MLX execution, and MLX LoRA training (L2). |
| `broker.py`, `cli.py`, `adapters/` | Operation state machine, JSON-line CLI, and Ollama client adapter (L3). |
| `errors.py`, `schema/` | Canonical typed errors and generated JSON schemas / dispatch tables (L0). |
| `tools/ledger.py`, `tools/genschema.py` | Architectural invariant checker and schema/table generator. |
| [`ORIGINAL_REMIT.md`](ORIGINAL_REMIT.md) | Original product intent and recorded amendments. |
| [`AGENTS.md`](AGENTS.md) | Layering, durability, one-writer, and accounting rules. |
| [`MATHS.md`](MATHS.md) | Mathematical foundation for plans and certificates. |
| [`FIRST_PRINCIPLES.md`](FIRST_PRINCIPLES.md) | Engineering decision log, measured numbers, and evidence links. |
| [`IMPLEMENTATION.md`](IMPLEMENTATION.md) | Complete staged build history and verification queue. |
| [`BUILD_STORY.md`](BUILD_STORY.md) | Narrative build history from first commit to release. |
| [`research/RESEARCH.md`](research/RESEARCH.md) | Answered engineering questions (Q1–Q80) and acceptance checks. |
| [`research/ACCEPTANCE_MATRIX.yaml`](research/ACCEPTANCE_MATRIX.yaml) | Complete acceptance matrix. |
| [`CONTRIBUTING.md`](CONTRIBUTING.md) | Development setup, testing, architecture rules, and reproduction reports. |
| [`SECURITY.md`](SECURITY.md) | Threat model and vulnerability disclosure policy. |

## License

Apache License 2.0 — see [`LICENSE`](LICENSE) and [`NOTICE`](NOTICE).

