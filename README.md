# Cassette

Cassette downloads a language model straight to an external USB-C drive on a consumer Mac,
runs it from that drive, trains it where it sits on the drive through atomic adapter commits,
and serves the trained model to agent clients such as Ollama — in one Python 3.13 process
using MLX and the Python standard library.

## Current status (2026-12-04 — Express Route Complete)

On 4 December 2026, Drew amended the project to an express completion scope focused on the
core drive-resident download, training, and Ollama workflow using micro models (dropping the
multi-hundred-gigabyte frontier model requirement):

- **External-drive checks:** LaCie Rugged USB-C cartridge volume measured (216/216 cells,
  0 errors, 65-minute sustained run) and verified across cartridge remount.
- **Verified downloads to the drive:** `smollm:135m` downloaded from Ollama (91.7 MB,
  interrupted at 8 MiB, resumed, SHA-256 verified) and `HuggingFaceTB/SmolLM-135M-Instruct`
  (271 MB, BF16) downloaded and prepared directly on the external cartridge, with zero model
  files on the Mac's internal storage.
- **Drive-resident training:** All three adapter training methods — fine-tuning (`ADAPTER_SFT`),
  preference training (`OFFLINE_ADAPTER_DPO`), and continued pretraining
  (`ADAPTER_CONTINUED_PRETRAINING`) — ran end-to-end on `SmolLM-135M-Instruct` directly on the
  LaCie cartridge, publishing atomic trained child revisions while preserving the frozen base.
- **Serving through Ollama:** The trained child model was served directly from the LaCie
  cartridge to the real Ollama app (`ollama run`), streaming a complete answer with zero
  internal-disk copies.
- **Automated proof & code accounting:** 336/336 tests passing (0 failed, 0 skipped), all 13
  isolated component-necessity proofs passing, and `tools/ledger.py` reporting 0 violations.

| Document | Role |
|---|---|
| [Remit](ORIGINAL_REMIT.md) | Product intent and the 2026-12-04 express-route amendment. |
| [Build rules](AGENTS.md) | Layering, durability, and accounting rules. |
| [Progress log](FIRST_PRINCIPLES.md) | Running work log, measured numbers, and raw evidence paths. |
| [Implementation queue](IMPLEMENTATION.md) | Machine steps (S01–S28) and express live closeout (L01–L05). |
| [Acceptance matrix](research/ACCEPTANCE_MATRIX.yaml) | Express acceptance rows and withdrawn big-model rows. |
| [Live runbook](PHASE_LIVE_RUNBOOK.md) | Live verification steps for the express route. |
| [Build story](BUILD_STORY.md) | Narrative history of building Cassette. |
| [Mathematics](MATHS.md) | Mathematical foundation for compiled plans and certificates. |
| [Research decisions](research/RESEARCH.md) | Answered engineering decisions (Q1–Q80). |
