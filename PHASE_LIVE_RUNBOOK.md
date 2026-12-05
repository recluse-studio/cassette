# PHASE LIVE runbook (Express Route — 2026-12-04)

S28 handed Cassette from deterministic machine proof to live execution with the principal
present. On 2026-12-04, Drew amended the remit and acceptance matrix to take the express
route to completion: no big/frontier model, micro models accepted, Ollama as the sole
required live client, proving external-drive verification, verified micro-model download,
drive-resident training, and answering through the real Ollama client.

## Authority and identity

This runbook is a human-executable projection of `research/ACCEPTANCE_MATRIX.yaml` through the
matrix-bound deferred manifest at `tests/fixtures/s26_deferred_live_rows.json`. The matrix remains
the release authority.

| Record | Immutable identity |
|---|---|
| Acceptance matrix `cassette-first-complete-release`, schema version 4 | `blake3:d431e796090426c85213fcdd26da2126837d823e38bc84e2285ce3223651a23d` |
| S26 deferred-live projection, `s26-deferred-live-v6` | `blake3:b7dac0d7afcc4bd4af2f8fe01145c31ff56755f7c3048b4fe507516656c6bb67` |
| S26 machine gate | `blake3:6304f37f8324a021fe67938111fba5e58162737fbb9c8fe2a628f397cf7caf09` |

The machine claim is `DEFERRED_TO_PHASE_LIVE_NOT_RUN`, and its outcome is
`READY_FOR_LIVE_FALSIFICATION_ONLY`.

## L01 — qualify the physical storage path

Qualify `s1_lacie_usb` (Drew's LaCie Rugged USB-C drive hosting `CassetteCartridge.asif`)
against `c1_air_24` (M4 MacBook Air, 24 GB) under `Q41-Q44`: measure read/write behavior,
verify durable writes across cartridge remount, and confirm no model bytes are placed on
internal storage.

## L02 — acquire immutable micro models directly to the cartridge

Run the two express micro-model source rows through Cassette's acquisition path:

- `source_ollama_micro_download`: `smollm:135m` (`sha256:b0b2a46174385c0adcaa77ff245ffeced5fc4a61447b6f221b2beb5c5a760133`, 91,739,413 bytes) with interrupt/resume and independent SHA-256 verification.
- `source_huggingface_micro_download`: `HuggingFaceTB/SmolLM-135M-Instruct` (`b5f4b394abe60fe0e4d666139e57bfce520302a9`, 271,169,421 bytes) downloaded and prepared directly on the cartridge.

## L03 — big-model compiled gates (withdrawn)

The big-model F4 (`3-8B` compiled) and F5 (`20-120B` sparse compiled) gates were withdrawn
by Drew's 2026-12-04 express-route amendment. No F4 or F5 pass is claimed.

## L04 — execute micro-model training and Ollama serving on the drive

Run `exec_c1_s1_micro_native`, `train_c1_s1_micro_tier_a`, `express_micro_answer_and_ollama`,
and `express_micro_ollama_client`:

- Run all three drive-resident adapter training jobs (`ADAPTER_SFT`, `OFFLINE_ADAPTER_DPO`,
  and `ADAPTER_CONTINUED_PRETRAINING`) directly against the prepared micro model on the LaCie
  cartridge, verifying finite gradients, loss recording, atomic child commits, and preservation
  of the frozen base generation.
- Serve the trained child model via Cassette's Ollama adapter (`cassette serve --client ollama`)
  and verify a real answer through the installed `/usr/local/bin/ollama` client.
- Keep all model, dataset, adapter, checkpoint, and journal bytes on the external cartridge.

## L05 — final verification and accounting closeout

Run the complete Python test suite and `tools/ledger.py --prove-j` cleanly on `main`, record
all measured live results and raw evidence paths in `FIRST_PRINCIPLES.md`, `IMPLEMENTATION.md`,
and `BUILD_STORY.md`, and push `main` to `origin/main`.
