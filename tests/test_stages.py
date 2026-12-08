# test_stages.py — the one acceptance test for each of the four release-and-paper stages (Q23/Q25/Q52/Q70/Q80); depends on store.py.
"""One test per stage. Each test is the only thing that closes its stage.

A stage starts when its folder ``evidence/stage<N>/`` exists. Before that the stage's test is
skipped with the reason "has not started". From the moment the folder exists the test fails until
``evidence/stage<N>/result.json`` records a complete, passing result. Nothing else closes a stage.

Set ``CASSETTE_VERIFY_DRIVE=1`` with the drive attached to also reload every recorded root from
its cartridge and check its identity. Each stage is closed by a run with that switch on.

Held-out score: mean next-token cross-entropy over the response tokens of one example, in nats
per token, computed by Cassette's own objective. Lower is better. "The score goes up" means this
loss goes down, decided by a paired bootstrap with a predeclared seed and trial count (Q17 rule).
"""

import json
import math
import os
import random
import re
import subprocess
import tomllib
from pathlib import Path

import pytest

REPO = Path(__file__).resolve().parent.parent
EVIDENCE = REPO / "evidence"
HELDOUT_COUNT = 50
BOOTSTRAP_SEED = 20261206
BOOTSTRAP_TRIALS = 10_000
OPEN_LICENSES = {"apache-2.0", "mit", "cc-by-4.0", "cc-by-sa-3.0", "cc-by-sa-4.0", "cc0-1.0", "odc-by"}
STAGE3_MODELS = {"smollm:135m", "smollm:360m", "smollm:1.7b"}
EXACT_PRECISIONS = {"F32", "F16", "BF16"}
DIGEST = re.compile(r"^(blake3|sha256):[0-9a-f]{64}$")


def _result(stage: int) -> dict:
    folder = EVIDENCE / f"stage{stage}"
    if not folder.is_dir():
        pytest.skip(f"Stage {stage} has not started")
    path = folder / "result.json"
    assert path.is_file(), f"Stage {stage} has started but {path.relative_to(REPO)} does not exist yet"
    return json.loads(path.read_text(encoding="utf-8"))


def _mean(values: list[float]) -> float:
    return sum(values) / len(values)


def _losses(record: dict, key: str) -> list[float]:
    values = record[key]
    assert isinstance(values, list) and len(values) == HELDOUT_COUNT, f"{key} needs one loss per held-out example"
    assert all(isinstance(v, (int, float)) and math.isfinite(v) and v > 0 for v in values), f"{key} has a non-finite loss"
    return [float(v) for v in values]


def _improves(base: list[float], trained: list[float], label: str) -> None:
    """Q70: the one-sided 95% upper bound of mean(trained - base) must be below zero."""
    differences = [t - b for b, t in zip(base, trained)]
    rng = random.Random(BOOTSTRAP_SEED)
    n = len(differences)
    means = sorted(_mean([differences[rng.randrange(n)] for _ in range(n)]) for _ in range(BOOTSTRAP_TRIALS))
    upper = means[int(0.95 * BOOTSTRAP_TRIALS)]
    assert upper < 0, (
        f"{label}: training did not lower held-out loss (base {_mean(base):.4f}, trained {_mean(trained):.4f}, "
        f"95% upper bound of the change {upper:+.4f})"
    )


def _digest(value: object, label: str) -> str:
    assert isinstance(value, str) and DIGEST.match(value), f"{label} must be a blake3 or sha256 digest"
    return value


def _resume(record: dict, label: str) -> None:
    """Q25/Q72: an interrupted and resumed run ends with the same adapter weights as an unbroken run."""
    window, total = record["interrupted_at_window"], record["total_windows"]
    assert isinstance(window, int) and isinstance(total, int) and 0 < window < total, (
        f"{label}: the interruption must fall strictly inside the run"
    )
    unbroken = _digest(record["uninterrupted_adapter_digest"], f"{label} unbroken adapter")
    resumed = _digest(record["interrupted_adapter_digest"], f"{label} resumed adapter")
    assert unbroken == resumed, f"{label}: the resumed run's adapter weights differ from the unbroken run's"


def _internal_disk_clean(scan: dict, label: str) -> None:
    """Q23: no model or training file lands on the Mac's internal disk."""
    assert scan["paths"], f"{label}: the internal-disk scan names no paths"
    assert scan["model_sized_files"] == [], f"{label}: model-sized files on the internal disk: {scan['model_sized_files']}"


def _verify_on_drive(roots: list[tuple[str, str, str]]) -> None:
    """Q1/Q57: with the drive attached, every recorded root reloads with its recorded identity."""
    if os.environ.get("CASSETTE_VERIFY_DRIVE") != "1":
        return
    from store import load_root

    for cartridge, root, identity in roots:
        assert Path(cartridge).is_dir(), f"cartridge {cartridge} is not attached"
        assert load_root(cartridge, root)["identity"] == identity, f"{root} on {cartridge} has a different identity"


def _ollama_model(model: dict, family: str) -> None:
    """Q52: every model comes from Ollama, at full precision, never from Hugging Face."""
    assert model["source"] == "ollama", f"{model['locator']} must come from Ollama"
    assert model["locator"].split("-")[0] == family, f"{model['locator']} is not {family}"
    assert model["precision"] in EXACT_PRECISIONS, f"{model['locator']} is quantized ({model['precision']}); use a full-precision tag"
    _digest(model["manifest_digest"], f"{model['locator']} Ollama manifest")


def _dataset(record: dict) -> tuple[list, list]:
    assert "huggingface" not in str(record["source_url"]).lower(), "the dataset must not come from Hugging Face"
    _digest(record["file_digest"], "dataset file")
    assert str(record["license"]).lower() in OPEN_LICENSES, f"dataset license {record['license']} is not an open license"
    train, heldout = record["train_example_ids"], record["heldout_example_ids"]
    assert len(heldout) == HELDOUT_COUNT and len(set(map(str, heldout))) == HELDOUT_COUNT, f"need {HELDOUT_COUNT} distinct held-out examples"
    assert len(set(map(str, train))) == len(train) and train, "training examples must be distinct"
    assert not set(map(str, train)) & set(map(str, heldout)), "held-out examples were also used for training"
    assert isinstance(record["train_tokens"], int) and record["train_tokens"] > 0, "record how many tokens training used"
    return train, heldout


def _section(text: str, heading: str) -> str:
    match = re.search(rf"^{re.escape(heading)}\s*$(.*?)(?=^#{{1,2}} |\Z)", text, re.M | re.S)
    assert match, f"missing section '{heading}'"
    return match.group(1)


def test_stage1_q70_q25_q23_training_changes_the_model():
    """Stage 1 (Q70/Q25/Q23, train_c1_s1_micro_tier_a): fine-tuning on the drive measurably changes SmolLM-135M.

    evidence/stage1/result.json records: model {source, locator, precision, manifest_digest, cartridge, base_root,
    base_identity}; dataset {source_url, file_digest, license, train_example_ids, heldout_example_ids, train_tokens};
    heldout {base_loss[50], trained_loss[50]}; trained {root, identity};
    questions [5 x {example_id, question, base_answer, trained_answer}];
    resume {interrupted_at_window, total_windows, uninterrupted_adapter_digest, interrupted_adapter_digest};
    internal_disk_scan {paths, model_sized_files}.
    """
    result = _result(1)
    model, trained = result["model"], result["trained"]
    _ollama_model(model, "smollm:135m")
    _, heldout = _dataset(result["dataset"])
    _improves(_losses(result["heldout"], "base_loss"), _losses(result["heldout"], "trained_loss"), "SmolLM-135M")
    assert _digest(trained["identity"], "trained identity") != _digest(model["base_identity"], "base identity")
    questions = result["questions"]
    assert len(questions) == 5, "ask exactly five questions"
    assert {str(q["example_id"]) for q in questions} <= set(map(str, heldout)), "questions must come from the held-out set"
    assert all(q["question"] and q["base_answer"] and q["trained_answer"] for q in questions)
    assert any(q["base_answer"] != q["trained_answer"] for q in questions), "the trained model answers every question identically"
    _resume(result["resume"], "SmolLM-135M")
    _internal_disk_clean(result["internal_disk_scan"], "SmolLM-135M")
    _verify_on_drive([(model["cartridge"], model["base_root"], model["base_identity"]),
                      (model["cartridge"], trained["root"], trained["identity"])])


def test_stage2_q52_q80_release_is_reproducible():
    """Stage 2 (Q52/Q80): the README states measured results, a stranger completes the quick start, the release is tagged.

    evidence/stage2/result.json records: release {tag, commit};
    walkthrough {tester, tester_not_involved, clean_mac, machine, macos_build, steps [{step, result}], issues_fixed};
    announcement_url.
    """
    result = _result(2)
    stage1 = json.loads((EVIDENCE / "stage1" / "result.json").read_text(encoding="utf-8"))
    readme = (REPO / "README.md").read_text(encoding="utf-8")

    works = _section(readme, "## What works")
    for value in (_mean(stage1["heldout"]["base_loss"]), _mean(stage1["heldout"]["trained_loss"])):
        assert f"{value:.3f}" in works, f"'What works' must state the Stage 1 held-out loss {value:.3f}"

    missing = _section(readme, "## What is not included")
    for term in ("Codex", "OpenClaw", "Hermes", "Tinker", "spinning"):
        assert term in missing, f"'What is not included' must mention {term}"

    quick = _section(readme, "## Quick start")
    commands = set(re.findall(r"add_parser\('([a-z-]+)'", (REPO / "cli.py").read_text(encoding="utf-8")))
    used = re.findall(r"^\s*cassette ([a-z-]+)", quick, re.M)
    assert used, "the quick start runs no cassette commands"
    assert set(used) <= commands, f"the quick start uses commands cli.py does not have: {sorted(set(used) - commands)}"
    assert {"go", "prepare", "train", "serve"} <= set(used), "the quick start must download, prepare, train and serve"

    walk = result["walkthrough"]
    assert walk["tester_not_involved"] is True and walk["clean_mac"] is True
    assert walk["tester"] and walk["machine"] and walk["macos_build"]
    assert walk["steps"] and all(step["result"] == "PASS" for step in walk["steps"]), "every quick-start step must pass"

    version = tomllib.loads((REPO / "pyproject.toml").read_text(encoding="utf-8"))["project"]["version"]
    release = result["release"]
    assert release["tag"] == f"v{version}", "the release tag must match pyproject.toml"
    tagged = subprocess.run(["git", "-C", str(REPO), "rev-parse", f"{release['tag']}^{{commit}}"],
                            capture_output=True, text=True)
    assert tagged.returncode == 0 and tagged.stdout.strip() == release["commit"], "the release tag is missing or points elsewhere"
    assert str(result["announcement_url"]).startswith("https://"), "record where the release was announced"


def test_stage3_q70_q25_q28_q23_experiments_for_the_paper():
    """Stage 3 (Q70/Q25/Q28/Q23): three model sizes train on the drive, against an in-memory baseline.

    evidence/stage3/result.json records: dataset (identical to Stage 1); models [one per STAGE3_MODELS, each with
    source, locator, precision, manifest_digest, cartridge, base_root, base_identity, trained_root, trained_identity,
    heldout {base_loss[50], trained_loss[50]}, cassette {seconds, drive_bytes_written},
    in_memory_baseline {tool, seconds, heldout_trained_loss[50]}, resume {...as Stage 1}, internal_disk_scan].
    paper/failures.md has the sections '## Big-model method' and '## Save times on a spinning disk'.
    """
    result = _result(3)
    stage1 = json.loads((EVIDENCE / "stage1" / "result.json").read_text(encoding="utf-8"))
    assert result["dataset"] == stage1["dataset"], "Stage 3 must use Stage 1's exact dataset split"
    models = {m["locator"].split("-")[0]: m for m in result["models"]}
    assert set(models) == STAGE3_MODELS and len(result["models"]) == 3, f"Stage 3 needs exactly {sorted(STAGE3_MODELS)}"
    roots = []
    for name, model in models.items():
        _ollama_model(model, name)
        base = _losses(model["heldout"], "base_loss")
        _improves(base, _losses(model["heldout"], "trained_loss"), name)
        _losses(model["in_memory_baseline"], "heldout_trained_loss")
        assert model["in_memory_baseline"]["tool"] and model["in_memory_baseline"]["seconds"] > 0
        assert model["cassette"]["seconds"] > 0 and model["cassette"]["drive_bytes_written"] > 0
        _resume(model["resume"], name)
        _internal_disk_clean(model["internal_disk_scan"], name)
        roots += [(model["cartridge"], model["base_root"], model["base_identity"]),
                  (model["cartridge"], model["trained_root"], model["trained_identity"])]
    failures = (REPO / "paper" / "failures.md").read_text(encoding="utf-8")
    for heading in ("## Big-model method", "## Save times on a spinning disk"):
        assert re.search(r"\d", _section(failures, heading)), f"'{heading}' must report measured numbers"
    _verify_on_drive(roots)


PAPER_SECTIONS = ("## Abstract", "## Introduction", "## Related work", "## Mathematical method",
                  "## System design", "## Experimental method", "## Results", "## What failed",
                  "## Discussion", "## Limitations", "## Conclusion", "## References")
REVIEW_THEMES = ("### Running models from storage", "### Training with less memory than the model",
                 "### Adapter fine-tuning", "### Checkpointing and crash-safe writes",
                 "### Content-addressed and verified storage", "### On-device and edge training")
MIN_REFERENCES = 60
MIN_REVIEW_WORDS = 3000
MIN_PAPER_WORDS = 9000
MIN_EQUATIONS = 8


def _cited(text):
    """Reference numbers cited in the text, from marks such as [7] or [3, 12]."""
    return {int(n) for group in re.findall(r"\[(\d+(?:\s*,\s*\d+)*)\]", text) for n in re.split(r"\s*,\s*", group)}


def test_stage4_q80_q35_paper_reports_the_measured_results():
    """Stage 4 (Q80/Q35): a full research paper with the measured results, the maths, and a thorough literature review.

    paper/cassette.md is the source and paper/cassette.pdf the built file. References are numbered
    lines "[n] authors, title, venue, year, https://link". paper/references.json lists every
    reference as {n, title, url, checked} where checked is the date the link was opened and the
    title confirmed. evidence/stage4/result.json records: preprint_url;
    submission {venue, reason, submitted, submission_id}.
    """
    result = _result(4)
    stage3 = json.loads((EVIDENCE / "stage3" / "result.json").read_text(encoding="utf-8"))
    paper = (REPO / "paper" / "cassette.md").read_text(encoding="utf-8")
    title = paper.splitlines()[0].lower()
    assert title.startswith("# ") and "train" in title and "drive" in title, "the title must state the central claim"
    sections = {heading: _section(paper, heading) for heading in PAPER_SECTIONS}
    assert len(paper.split()) >= MIN_PAPER_WORDS, f"the paper needs at least {MIN_PAPER_WORDS} words"
    assert 150 <= len(sections["## Abstract"].split()) <= 300, "the abstract is 150 to 300 words"

    entries = re.findall(r"^\[(\d+)\] .*https?://\S+", sections["## References"], flags=re.MULTILINE)
    numbers = [int(n) for n in entries]
    assert numbers == list(range(1, len(numbers) + 1)), "references are numbered 1, 2, 3, ... each with a link"
    assert len(numbers) >= MIN_REFERENCES, f"cite at least {MIN_REFERENCES} works"
    body = paper[: paper.index("## References")]
    assert _cited(body) == set(numbers), "every reference is cited in the text, and every citation has a reference"
    checked = json.loads((REPO / "paper" / "references.json").read_text(encoding="utf-8"))
    assert sorted(item["n"] for item in checked) == numbers, "paper/references.json lists every reference"
    for item in checked:
        assert item["title"] and str(item["url"]).startswith("http"), f"reference {item['n']} needs a title and link"
        assert re.match(r"^\d{4}-\d{2}-\d{2}$", item["checked"]), f"reference {item['n']} was not opened and confirmed"

    review = sections["## Related work"]
    assert len(review.split()) >= MIN_REVIEW_WORDS, f"the literature review needs at least {MIN_REVIEW_WORDS} words"
    for theme in REVIEW_THEMES:
        part = re.search(rf"^{re.escape(theme)}\s*$(.*?)(?=^#{{1,3}} |\Z)", review, flags=re.MULTILINE | re.DOTALL)
        assert part, f"Related work needs the part '{theme}'"
        assert len(_cited(part.group(1))) >= 6, f"'{theme}' must discuss at least six works"

    maths = sections["## Mathematical method"]
    assert len(re.findall(r"\$\$.+?\$\$", maths, flags=re.DOTALL)) >= MIN_EQUATIONS, "state the method in equations"
    for term in ("cross-entropy", "bootstrap", "adapter", "digest"):
        assert term in maths.lower(), f"Mathematical method must define '{term}'"

    results = sections["## Results"]
    for model in stage3["models"]:
        assert model["locator"] in results, f"Results must report {model['locator']}"
        for key in ("base_loss", "trained_loss"):
            value = _mean(model["heldout"][key])
            assert f"{value:.3f}" in results, f"Results must state {model['locator']} {key} {value:.3f}"
    assert re.search(r"\d", sections["## What failed"]), "What failed must give the measured numbers"

    assert (REPO / "paper" / "cassette.pdf").read_bytes().startswith(b"%PDF"), "build paper/cassette.pdf"
    assert str(result["preprint_url"]).startswith("https://"), "record the preprint link"
    submission = result["submission"]
    assert submission["venue"] and submission["reason"] and submission["submission_id"]
    assert re.match(r"^\d{4}-\d{2}-\d{2}$", submission["submitted"])
