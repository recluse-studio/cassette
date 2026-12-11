# Contributing to Cassette

Contributions, independent reproductions on other Apple Silicon Macs and external drives, and bug fixes are welcome.

## Development Setup

Requirements: Apple Silicon Mac (macOS), Python 3.13, [`uv`](https://docs.astral.sh/uv/), and Git.

```bash
git clone https://github.com/recluse-studio/cassette.git
cd cassette
uv sync --frozen
source .venv/bin/activate
```

## Running Tests & Verification

Cassette enforces both its test suite and its architectural accounting ledger:

```bash
# Run the full test suite
python -m pytest -q

# Run the architectural ledger check (layers, runtime confinement, header deps, pins)
python tools/ledger.py .
```

## Architectural Rules

Before modifying core modules, read [`AGENTS.md`](AGENTS.md). Key invariants enforced mechanically by `tools/ledger.py`:

1. **Strict downward layers:**
   - `L0`: `errors.py`, `schema/` (generated)
   - `L1`: `store.py`
   - `L2`: `sources.py`, `compiler.py`, `pager.py`, `trainer.py` (siblings never import each other)
   - `L3`: `broker.py`, `cli.py`, `adapters/`
2. **Runtime confinement:** `mlx` is imported only in `pager.py` and `trainer.py`.
3. **One-writer law:** `store.py` owns cartridge path creation and extent grants; every on-disk object type has one writer module.
4. **No model-specific branches:** Model differences live in data (manifests, plans, dispatch tables), never `if model_family == ...`.
5. **No silent fallbacks:** Missing invariants raise canonical typed errors from `errors.py`.
6. **File header line 1:** Every authored Python module declares its role and intra-repo imports on line 1, verified by `tools/ledger.py`.
7. **Generated files:** Do not hand-edit `schema/tables.py`, `schema/validator.py`, or `schema/*.json`; regenerate them via `python tools/genschema.py`.

## Commit Messages

Every commit message answers three questions (verified by `tools/ledger.py`):

```text
Short imperative summary

Failed before: <matrix row, Qn acceptance check, or concrete defect>
Reused instead of authored: <stdlib / MLX / existing module primitive reused>
Deleted: <what was removed, or "Nothing was deleted.">
```

## Submitting Reproductions

Measured runs on NVMe SSDs, USB4 enclosures, spinning HDDs, or other Apple Silicon chips are especially valuable. Use the **Reproduction Report** issue template and attach the resulting JSON receipt from your run.
