# Cassette

Cassette downloads a language model from Ollama straight to an external drive on an Apple Silicon
Mac, runs it from that drive, fine-tunes it where it sits on the drive, and serves the result to the
Ollama app. Nothing model-sized is written to the Mac's internal disk. It is one Python 3.13
process on MLX and the Python standard library.

Version 0.1.0. Apache-2.0. A 25-example run changes the model only a little, so its answers can
start the same as before training; the measured 250-example run is below.

## What works

Measured on a MacBook Air (M4, 24 GB) with a LaCie Rugged USB-C drive, 8 December 2026. The full
record is `evidence/stage1/result.json`.

- **Download to the drive.** `smollm:135m-instruct-v0.2-fp16` comes from the Ollama registry onto
  the drive and every file's SHA-256 is checked: 270,898,452 bytes. An interrupted download
  resumes from its last saved checkpoint.
- **Run from the drive.** Cassette reads the Ollama GGUF file directly. It restores the original
  weight layout exactly, and it takes the tokenizer and chat template from the file. Asked "What
  is the capital of France?", the model answers "The capital of France is Paris...".
- **Train on the drive.** Adapter fine-tuning (LoRA, rank 8, on the feed-forward output of the
  last four layers, learning rate 1.0) on 250 examples from the Dolly 15k instruction set lowered the mean loss on
  50 held-out examples from **2.986** to **2.415**. All 50 improved. A paired bootstrap gives a
  95% upper bound of -0.467 on the change. The 1,000 updates took 3,283 s and wrote 589 MB to the
  drive.
- **Resume after an interruption.** A run stopped with Ctrl-C after 502 of 1,000 updates and then
  resumed ends with adapter weights identical, byte for byte, to a run that was never stopped.
- **Serve to Ollama.** `cassette serve --client ollama` offers the model on the drive to the real
  `ollama` program.

## What is not included

- Clients other than Ollama. Codex, OpenClaw, Hermes and custom clients have adapters in the code,
  but none was proved end to end for this release.
- Tinker and other hosted training services.
- Large models. This release is tested only on small SmolLM models.
- Hugging Face downloads. The code can download from Hugging Face, but this release proves only Ollama.
- Fast saves on a spinning disk. The LaCie Rugged used here behaves as a hard disk: one forced
  flush took 1.44 s (median). Training works on it because it saves once per update, but speed on a
  spinning disk is not reported as working; see `paper/failures.md`.
- Training methods other than adapter fine-tuning from the command line. Preference training and
  continued pretraining exist in the code but have no `cassette` command.

## Quick start

You need an Apple Silicon Mac, [uv](https://docs.astral.sh/uv/), git, the
[Ollama app](https://ollama.com/download), and an external drive formatted as APFS with about
1 GB free. Each `cassette` command prints one JSON line. Every ID below (connection, model, drive,
download) is the `operation_id` field of the line the named command printed. Replace `MyDrive` with your drive's name as it appears under `/Volumes`.

Install. If you do not have uv yet, install it first with
`curl -LsSf https://astral.sh/uv/install.sh | sh` and open a new Terminal window.

```bash
git clone https://github.com/recluse-studio/cassette.git
cd cassette
uv sync --frozen
source .venv/bin/activate
```

Connect to Ollama and choose the model. The first command prints the connection ID; the second
prints the model ID.

```bash
cassette connect --source ollama --public
cassette select-model --connection CONNECTION_ID --model smollm:135m-instruct-v0.2-fp16
```

Choose the drive. `drives` lists mounted APFS volumes; copy your drive's `volume_uuid`. The
second command prints the drive ID.

```bash
cassette drives
cassette select-drive --volume VOLUME_UUID
```

Download. The first `go` checks the drive and pauses with exit code 2, printing the download ID. Run
`watch-remount` with that ID, then unplug the drive and plug it back in. When `watch-remount`
finishes, run the same `go` again with the same key. It downloads about 271 MB to the drive and
checks every byte.

```bash
cassette go --source-selection MODEL_ID --drive-selection DRIVE_ID --key my-download
cassette watch-remount DOWNLOAD_ID
cassette go --source-selection MODEL_ID --drive-selection DRIVE_ID --key my-download
```

Prepare the model on the drive and ask it something:

```bash
cassette prepare --source-selection MODEL_ID --drive-selection DRIVE_ID --acquisition DOWNLOAD_ID
cassette ask --drive-selection DRIVE_ID --prompt "What is the capital of France?"
```

Train. Download the Dolly 15k instruction set (CC BY-SA 3.0) from GitHub to the drive, then
fine-tune on 25 examples. This took about six minutes on a MacBook Air M4; `--examples 250` takes
about an hour.
The default learning rate is 0.3. The measured run above used 1.0, but 1.0 diverged on another
set of 25 examples, so the default is lower. If training is interrupted, run the same command with
the same key to resume.

```bash
curl -fL -o /Volumes/MyDrive/dolly.jsonl https://raw.githubusercontent.com/databrickslabs/dolly/2305eb7f2f4b3beb2379f34c6addf335b46c4b43/data/databricks-dolly-15k.jsonl
cassette train --drive-selection DRIVE_ID --dataset /Volumes/MyDrive/dolly.jsonl --examples 25 --key my-training
```

Serve the trained model to Ollama. Leave `serve` running, and in a second Terminal window point
the `ollama` program at it (the Ollama app must be installed):

```bash
cassette serve --drive-selection DRIVE_ID --client ollama --port 11500 --name smollm-trained
```

```bash
OLLAMA_HOST=127.0.0.1:11500 ollama run smollm-trained "What is the capital of France?"
```

## Documents

| Document | Role |
|---|---|
| [Remit](ORIGINAL_REMIT.md) | Product intent and its amendments. |
| [Build rules](AGENTS.md) | Layering, durability and accounting rules. |
| [Progress log](FIRST_PRINCIPLES.md) | Decisions, measured numbers and evidence paths. |
| [Implementation queue](IMPLEMENTATION.md) | The four release stages and earlier steps. |
| [Acceptance matrix](research/ACCEPTANCE_MATRIX.yaml) | Acceptance rows. |
| [Mathematics](MATHS.md) | Mathematical foundation for plans and certificates. |
| [Research decisions](research/RESEARCH.md) | Answered engineering questions (Q1–Q80). |
