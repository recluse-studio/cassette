# stage_experiment.py — Stage 1/3 measurement helper: dataset split, held-out scoring, answers, drive training, resume and disk scan (Q70/Q25/Q23); depends on broker.py, compiler.py, pager.py, store.py, trainer.py.
"""Run one measured step of a release-and-paper stage and write its JSON record.

Every number a stage result reports comes from a record this script writes. Subcommands:

  split    choose the 50 held-out and the training examples, render them with the model's own
           chat template, and save token sequences with response-only label masks
  score    held-out loss per example: Cassette's ADAPTER_SFT objective, mean next-token
           cross-entropy over the response tokens, in nats per token
  ask      greedy answers to the first five held-out questions
  train    freeze adapters and the training sequences on the cartridge, then run broker.train_native
  probe    in-memory learning-rate check on a small subset; it writes nothing to the cartridge
  scan     list files of 50 MB or more created on the internal disk since a marker file

The cartridge is the only place model, dataset pages and checkpoints are written. Records go in
the run folder named by --run (on the LaCie).
"""

import argparse
import asyncio
from contextlib import closing
import hashlib
import json
import math
import os
from pathlib import Path
import random
import signal
import subprocess
import sys
import time

REPO = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(REPO))

from broker import CanonicalBroker  # noqa: E402
from compiler import render_native_input  # noqa: E402
from pager import NativeTransformer, memory_profile  # noqa: E402
from store import (  # noqa: E402
    CapacityCoordinator, canonical_bytes, commit_generation, digest_bytes, load_root, read_training_page,
    recover_generation,
)
from trainer import TrainingResourceProfile, native_training_state, prepare_native_training  # noqa: E402

SPLIT_SEED = 20261206
HELDOUT_COUNT = 50
GIB, MIB = 1024**3, 1024**2


def _write(path: Path, record: dict) -> None:
    path.write_text(json.dumps(record, indent=1, sort_keys=True) + "\n", encoding="utf-8")


def _read(path: Path) -> dict:
    return json.loads(path.read_text(encoding="utf-8"))


def _messages(example: dict) -> list[dict]:
    """Dolly fields to one user turn: the instruction, then its context when the example has one."""
    question = example["instruction"].strip()
    if example.get("context", "").strip():
        question += "\n\n" + example["context"].strip()
    return [{"role": "user", "content": question}]


def _sequence(cartridge, root, example) -> dict:
    prompt = render_native_input(cartridge, root, _messages(example), [])["token_ids"]
    full = render_native_input(cartridge, root, _messages(example) + [
        {"role": "assistant", "content": example["response"].strip()}], [])["token_ids"]
    if full[:len(prompt)] != prompt:
        raise SystemExit("the rendered answer does not extend the rendered prompt")
    return {"tokens": full, "mask": [0] * len(prompt) + [1] * (len(full) - len(prompt))}


def split(args) -> None:
    cartridge = Path(args.cartridge)
    root = recover_generation(cartridge).root_digest
    data = Path(args.dataset).read_bytes()
    rows = [json.loads(line) for line in data.decode("utf-8").splitlines() if line.strip()]
    order = list(range(len(rows)))
    random.Random(SPLIT_SEED).shuffle(order)
    heldout, train, skipped = [], [], 0
    if args.same_as:
        # Stage 3: the exact Stage 1 examples in the same roles, rendered with this model's own tokenizer and template.
        reference = _read(Path(args.same_as))
        for role, target in (("heldout", heldout), ("train", train)):
            for item in reference[role]:
                sequence = _sequence(cartridge, root, rows[item["id"]])
                if len(sequence["tokens"]) > args.max_tokens:
                    raise SystemExit(f"example {item['id']} renders to {len(sequence['tokens'])} tokens on this model")
                target.append({"id": item["id"], "question": item["question"], "sequence": sequence,
                               "same_tokens_as_reference": sequence == item["sequence"]})
        skipped, order = reference["skipped_before_filled"], []
    for index in order:
        if len(heldout) == HELDOUT_COUNT and len(train) == args.train_count:
            break
        example = rows[index]
        if not example["response"].strip():
            skipped += 1
            continue
        sequence = _sequence(cartridge, root, example)
        if len(sequence["tokens"]) > args.max_tokens:
            skipped += 1
            continue
        target = heldout if len(heldout) < HELDOUT_COUNT else train
        target.append({"id": index, "question": _messages(example)[0]["content"], "sequence": sequence})
    _write(Path(args.run) / "split.json", {
        "dataset_sha256": "sha256:" + hashlib.sha256(data).hexdigest(), "records": len(rows),
        "seed": SPLIT_SEED, "max_tokens": args.max_tokens, "skipped_before_filled": skipped,
        "heldout": heldout, "train": train,
        "train_tokens": sum(len(item["sequence"]["tokens"]) for item in train),
        "train_response_tokens": sum(sum(item["sequence"]["mask"]) for item in train),
        "root": root})


def _runtime(cartridge, root, horizon, name):
    profile = memory_profile()
    return NativeTransformer(cartridge, root, profile, name, digest_bytes(name.encode()),
                             purpose="EXACT_SOURCE_TRAINING", horizon=horizon), profile


def _zero_adapter(runtime) -> dict:
    """objective() needs one adapter window; b = 0 adds exactly zero, so the score is the root's own model."""
    name = runtime.graph["nodes"][-1]["weights"][0]
    rows, columns = runtime.maps[name]["shape"]
    return {name: {"a": [[0.0] * columns], "b": [[0.0] for _ in range(rows)], "scale": 1.0}}


def score(args) -> None:
    cartridge = Path(args.cartridge)
    root = args.root or recover_generation(cartridge).root_digest
    examples = _read(Path(args.run) / "split.json")["heldout"]
    runtime, _ = _runtime(cartridge, root, max(len(e["sequence"]["tokens"]) for e in examples), "stage-score")
    adapter = _zero_adapter(runtime)
    started = time.monotonic()
    losses = [runtime.objective("ADAPTER_SFT", {"sequence": e["sequence"]}, adapter)["loss"] for e in examples]
    _write(Path(args.run) / args.out, {"root": root, "identity": load_root(cartridge, root)["identity"],
                                       "losses": losses, "mean": sum(losses) / len(losses),
                                       "seconds": time.monotonic() - started})


def ask(args) -> None:
    cartridge = Path(args.cartridge)
    root = args.root or recover_generation(cartridge).root_digest
    identity = load_root(cartridge, root)["identity"]
    examples = _read(Path(args.run) / "split.json")["heldout"][:5]
    answers = []
    with closing(CanonicalBroker(Path(args.run) / "operations")) as broker:
        owner = CapacityCoordinator(cartridge)
        for example in examples:
            request = {"protocol_version": "1", "operation": "run", "target": identity,
                       "idempotency_key": f"{args.out}-{example['id']}",
                       "arguments": {"messages": [{"role": "user", "content": example["question"]}], "tools": [],
                                     "seed": 0, "temperature": 0.0, "max_tokens": args.max_tokens}}
            outcome = asyncio.run(broker.generate_native(request, cartridge, memory_profile(), owner))
            text = "".join(event["payload"].get("text", "") for event in broker.events(outcome["operation_id"])
                           if "token_index" in event["payload"])
            answers.append({"example_id": example["id"], "question": example["question"], "answer": text,
                            "root": outcome["result"].get("root_digest", root)})
    _write(Path(args.run) / args.out, {"root": root, "identity": identity, "answers": answers})


def _resource_profile(memory: dict, compute_ns: int = 2_000_000_000) -> TrainingResourceProfile:
    """The admission profile of the 4 December run: the 14 November measured LaCie cartridge rates."""
    return TrainingResourceProfile(
        profile_evidence_digest=digest_bytes(b"lacie-cassette-cartridge-20261114-sha256:9c05858e35543979"),
        physical_memory_bytes=memory["physical_bytes"],
        recommended_max_working_set_bytes=memory["recommended_max_working_set_bytes"],
        executor_memory_bytes=memory["execution_bytes"], other_memory_bytes=memory["other_observed_bytes"],
        sustained_read_bytes_per_second=24 * MIB, sustained_write_bytes_per_second=4 * MIB,
        minimum_sustained_read_bytes_per_second=16 * MIB, minimum_sustained_write_bytes_per_second=2 * MIB,
        write_amplification_p95_numerator=2, write_amplification_p95_denominator=1,
        declared_endurance_bytes=500 * GIB, lifetime_written_bytes=1 * GIB,
        predicted_thermal_duty_ppm=400_000, maximum_thermal_duty_ppm=800_000, maximum_write_duty_ppm=800_000,
        external_power=True, job_limit_seconds=48 * 3600, compute_nanoseconds_per_update_p95=compute_ns)


def _adapters(runtime, targets: list[str], rank: int, scale: float, seed: int) -> dict:
    """LoRA initialisation: A small Gaussian rows, B zero, so training starts from the base model exactly."""
    rng = random.Random(seed)
    result = {}
    for name in targets:
        rows, columns = runtime.maps[name]["shape"]
        result[name] = {"a": [[rng.gauss(0.0, 1.0 / math.sqrt(columns)) for _ in range(columns)] for _ in range(rank)],
                        "b": [[0.0] * rank for _ in range(rows)], "scale": scale}
    return result


def _targets(runtime, kinds: list[str], layers: list[int]) -> list[str]:
    names = {node["id"]: node["weights"][0] for node in runtime.graph["nodes"] if node["weights"]}
    return sorted(names[f"layer.{layer}.{kind}"] for layer in layers for kind in kinds)


def _du(path: Path) -> int:
    return int(subprocess.run(["du", "-sk", str(path)], capture_output=True, text=True, check=True).stdout.split()[0]) * 1024


def train(args) -> None:
    cartridge = Path(args.cartridge)
    run = Path(args.run)
    settings = _read(run / "settings.json")
    data = _read(run / "split.json")
    base = data["root"]
    pin = recover_generation(cartridge)
    owner = CapacityCoordinator(cartridge)
    if pin.root_digest != base:
        # Each run starts from the frozen base so the two resume runs are comparable.
        commit_generation(cartridge, f"reset-{args.key}", base, expected_parent_root=pin.root_digest,
                          capacity_controller=owner, operation_id=f"reset-{args.key}")
    sequences = [item["sequence"] for item in data["train"]]
    horizon = max(len(s["tokens"]) for s in sequences)
    runtime, profile = _runtime(cartridge, base, horizon, "stage-train-probe")
    adapters = _adapters(runtime, _targets(runtime, settings["kinds"], settings["layers"]),
                         settings["rank"], settings["scale"], settings["seed"])
    window = max(len(a["a"]) * (len(a["a"][0]) + len(a["b"])) * 4 for a in adapters.values())
    bytes_before, started = _du(cartridge), time.monotonic()
    checkpoint, manifest = prepare_native_training(
        cartridge, base, "ADAPTER_SFT", adapters, [canonical_bytes({"sequence": s}) for s in sequences],
        epochs=settings["epochs"], learning_rate=settings["learning_rate"], precision="FP32", seed=settings["seed"],
        window_limit_bytes=settings["window_limit_bytes"], reference_root=None, beta=0.1, capacity_controller=owner,
        resource_profile=_resource_profile(profile, settings.get("compute_ns_per_update", 2_000_000_000)), memory_peak_bytes=runtime.training_peak_bytes(window))
    prepared = time.monotonic() - started
    del runtime
    request = {"protocol_version": "1", "operation": "train", "target": load_root(cartridge, base)["identity"],
               "idempotency_key": args.key, "arguments": {"checkpoint_root": checkpoint, "manifest_digest": manifest}}
    with closing(CanonicalBroker(run / "operations")) as broker:
        outcome = asyncio.run(broker.train_native(request, cartridge, profile, owner))
    if outcome["state"] != "SUCCEEDED":
        raise SystemExit(json.dumps(outcome))
    child, final = outcome["result"]["root_digest"], outcome["result"]["manifest_digest"]
    state = native_training_state(cartridge, child, final)
    pages = b"".join(read_training_page(cartridge, child, row["page_digest"]) for row in state["adapters"])
    _write(run / f"train-{args.key}.json", {
        "key": args.key, "base_root": base, "checkpoint_root": checkpoint, "prepared_manifest": manifest,
        "child_root": child, "child_identity": load_root(cartridge, child)["identity"],
        "generation_child_id": outcome["result"]["identity"], "final_manifest": final,
        "adapter_digest": "sha256:" + hashlib.sha256(pages).hexdigest(),
        "adapters": [row["tensor_id"] for row in state["adapters"]], "losses": state["losses"],
        "updates": len(state["losses"]), "prepare_seconds": prepared, "total_seconds": time.monotonic() - started,
        "drive_bytes_written": _du(cartridge) - bytes_before, "settings": settings})


def probe(args) -> None:
    """In-memory SGD on the same objective, to choose a learning rate before the drive run."""
    cartridge = Path(args.cartridge)
    run = Path(args.run)
    settings = {**_read(run / "settings.json"), **json.loads(args.override or "{}")}
    data = _read(run / "split.json")
    train_set, heldout = data["train"][:args.steps], data["heldout"][:args.heldout]
    horizon = max(len(e["sequence"]["tokens"]) for e in train_set + heldout)
    runtime, _ = _runtime(cartridge, data["root"], horizon, "stage-probe")
    adapters = _adapters(runtime, _targets(runtime, settings["kinds"], settings["layers"]),
                         settings["rank"], settings["scale"], settings["seed"])
    mean = lambda: sum(runtime.objective("ADAPTER_SFT", {"sequence": e["sequence"]}, adapters)["loss"]
                       for e in heldout) / len(heldout)
    before, started, losses = mean(), time.monotonic(), []
    for example in train_set:
        for name in sorted(adapters):
            result = runtime.objective("ADAPTER_SFT", {"sequence": example["sequence"]}, adapters, differentiate=name)
            for key in ("a", "b"):
                adapters[name][key] = [[value - settings["learning_rate"] * grad for value, grad in zip(row, grad_row)]
                                       for row, grad_row in zip(adapters[name][key], result["gradients"][key])]
            losses.append(result["loss"])
    seconds = time.monotonic() - started
    print(json.dumps({"settings": settings, "heldout_before": before, "heldout_after": mean(),
                      "train_loss_first": sum(losses[:20]) / 20, "train_loss_last": sum(losses[-20:]) / 20,
                      "updates": len(losses), "seconds_per_update": seconds / len(losses)}))


def scan(args) -> None:
    marker = Path(args.marker)
    found = []
    # Cloud-storage placeholders (File Provider) are synced folders Cassette never writes; listing them
    # takes hours, so each excluded folder is recorded beside the scanned paths.
    prune = [item for path in args.exclude for item in ("-path", path, "-prune", "-o")]
    for base in args.paths:
        result = subprocess.run(["find", base, "-xdev", *prune, "-type", "f", "-size", "+50M", "-newer", str(marker),
                                 "-print"], capture_output=True, text=True)
        found += [line for line in result.stdout.splitlines() if line]
    # Other programs on this Mac also write large files; each one found is recorded with its signature, and
    # only files whose bytes are model or training data count against Q23.
    candidates = []
    for path in found:
        # A system file this user cannot read (such as macOS's sleepimage) is still recorded, classified by name only.
        try:
            with open(path, "rb") as handle:
                head = handle.read(16)
        except PermissionError:
            head = None
        info = os.stat(path)
        safetensors = head is not None and len(head) >= 10 and head[8:10] == b'{"'
        model = ((head or b"")[:4] == b"GGUF" or safetensors
                 or path.endswith((".gguf", ".safetensors", ".npz", ".mlx", ".bin", ".pt", ".pth")))
        candidates.append({"path": path, "bytes": info.st_size, "created": info.st_birthtime,
                           "modified": info.st_mtime, "created_during_run": info.st_birthtime > marker.stat().st_mtime,
                           "kind": subprocess.run(["file", "-b", path], capture_output=True, text=True).stdout.strip(),
                           "readable": head is not None, "model_or_training_data": model})
    _write(Path(args.run) / args.out, {"paths": args.paths, "excluded": args.exclude, "since": marker.stat().st_mtime,
                                       "large_files_modified": candidates,
                                       "model_sized_files": [item["path"] for item in candidates
                                                             if item["model_or_training_data"]]})


def result(args) -> None:
    """Assemble a stage result from this run's records only; nothing here is measured or typed in."""
    run = Path(args.run)
    model, dataset = _read(Path(args.model)), _read(Path(args.dataset_record))
    data, base, trained = _read(run / "split.json"), _read(run / "score-base.json"), _read(run / "score-trained.json")
    unbroken, resumed = _read(run / f"train-{args.unbroken}.json"), _read(run / f"train-{args.interrupted}.json")
    interruption = _read(run / "interruption.json")
    asked = {name: {a["example_id"]: a for a in _read(run / f"ask-{name}.json")["answers"]} for name in ("base", "trained")}
    if trained["root"] != unbroken["child_root"] or base["root"] != data["root"] != unbroken["base_root"]:
        raise SystemExit("the scored roots differ from the trained run's roots")
    record = {
        "model": {**model, "base_root": data["root"], "base_identity": base["identity"]},
        "dataset": {**dataset, "train_example_ids": [e["id"] for e in data["train"]],
                    "heldout_example_ids": [e["id"] for e in data["heldout"]], "train_tokens": data["train_tokens"],
                    "train_response_tokens": data["train_response_tokens"], "max_tokens": data["max_tokens"],
                    "split_seed": data["seed"]},
        "heldout": {"base_loss": base["losses"], "trained_loss": trained["losses"],
                    "base_mean": base["mean"], "trained_mean": trained["mean"]},
        # The identity is read from the trained root on the drive; the generation pointer's child ID is a different value.
        "trained": {"root": unbroken["child_root"],
                    "identity": load_root(model["cartridge"], unbroken["child_root"])["identity"]},
        "questions": [{"example_id": i, "question": asked["base"][i]["question"],
                       "base_answer": asked["base"][i]["answer"], "trained_answer": asked["trained"][i]["answer"]}
                      for i in [e["id"] for e in data["heldout"][:5]]],
        "resume": {"interrupted_at_window": interruption["updates_before_interrupt"],
                   "total_windows": unbroken["updates"],
                   "uninterrupted_adapter_digest": unbroken["adapter_digest"],
                   "interrupted_adapter_digest": resumed["adapter_digest"],
                   "interrupt": interruption},
        "internal_disk_scan": _read(run / "scan.json"),
        "training": {key: unbroken[key] for key in ("settings", "updates", "prepare_seconds", "total_seconds",
                                                    "drive_bytes_written", "adapters", "losses")},
    }
    _write(Path(args.out), record)


def main() -> None:
    # A job started in the background of a non-interactive shell inherits SIGINT as ignored; the
    # resume proof interrupts with SIGINT exactly as Ctrl-C does in a terminal, so restore that handler.
    signal.signal(signal.SIGINT, signal.default_int_handler)
    parser = argparse.ArgumentParser()
    parser.add_argument("--cartridge", required=True)
    parser.add_argument("--run", required=True)
    commands = parser.add_subparsers(dest="command", required=True)
    s = commands.add_parser("split")
    s.add_argument("--dataset", required=True)
    s.add_argument("--train-count", type=int, required=True)
    s.add_argument("--max-tokens", type=int, required=True)
    s.add_argument("--same-as", help="Render this earlier split's exact examples instead of drawing a new split.")
    for name in ("score", "ask"):
        c = commands.add_parser(name)
        c.add_argument("--root")
        c.add_argument("--out", required=True)
        c.add_argument("--max-tokens", type=int, default=96)
    t = commands.add_parser("train")
    t.add_argument("--key", required=True)
    p = commands.add_parser("probe")
    p.add_argument("--steps", type=int, default=60)
    p.add_argument("--heldout", type=int, default=20)
    p.add_argument("--override")
    d = commands.add_parser("scan")
    d.add_argument("--marker", required=True)
    d.add_argument("--out", required=True)
    d.add_argument("--paths", nargs="+", default=["/Users", "/private/var", "/tmp"])
    d.add_argument("--exclude", nargs="*", default=[])
    r = commands.add_parser("result")
    r.add_argument("--model", required=True)
    r.add_argument("--dataset-record", required=True)
    r.add_argument("--unbroken", required=True)
    r.add_argument("--interrupted", required=True)
    r.add_argument("--out", required=True)
    args = parser.parse_args()
    {"result": result, "split": split, "score": score, "ask": ask, "train": train, "probe": probe, "scan": scan}[args.command](args)


if __name__ == "__main__":
    main()
