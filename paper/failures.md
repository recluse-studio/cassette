# What failed

Two approaches did not work. Both were measured on the MacBook Air (M4, 24 GB) with the LaCie
Rugged drive, and both are reported here with their numbers so the paper does not claim them.

## Big-model method

The plan for models larger than memory was a compiled path. It rewrites the output matrix in exact
rational arithmetic, one 2x2 block (window) at a time, and saves each block durably before the next.
On 10 November 2026 it was run unchanged on a real 160M model (Live160, output matrix
32,000 x 768):

| Measurement | Value |
|---|---|
| Windows in the output matrix | 6,144,000 |
| Prompt tokens in the one observed case | 34 |
| Teacher capture of that case | 239.4 s, 222,702,746 bytes of observations |
| Compilation of 2 windows | 268.18 s, so 134.09 s per window |
| Projected time for all windows | 9,535 days |

Each window is one 2x2 block with a 16-byte description, so the finished description is as large as
the matrix it describes: no bytes are saved. Only the output matrix is transformed, and the compiled
runtime accepts only prompts identical to the observed one. The method therefore cannot run a model
larger than memory, and it was withdrawn. Every result in the paper uses models that fit in memory.

Raw record: `/Volumes/LaCie/drewwiberg-lacie/codex-runtime/cassette-live-20261110/compile-probe.out`.

## Save times on a spinning disk

Every durable write in Cassette ends with `F_FULLFSYNC`, which forces the drive to put the bytes on
its medium. On 11 November 2026 the latency of one forced flush after a 4 KiB write was measured,
eight samples per location:

| Location | Median | Minimum | Maximum |
|---|---|---|---|
| Cartridge image on the LaCie (`/Volumes/CassetteCartridge`) | 1.44 s | 0.81 s | 2.28 s |
| LaCie volume directly | 0.20 s | 0.15 s | 0.29 s |

The 5 TB LaCie Rugged is sold as a hard disk, and macOS reports no media type for it. At 1.44 s per
flush, anything that saves once per generated token is limited to well under one token per second,
so the planned speed floor of ten tokens per second cannot be met by per-token saving on this drive.
Training saves once per update instead. In Stage 1, 1,000 updates with their durable checkpoints
took 3,283 s, 3.28 s each on average, so the flush is a large share of each step. Speed on a spinning disk is therefore
not reported as working, and the release excludes it.

Raw record: `/Volumes/LaCie/drewwiberg-lacie/codex-runtime/cassette-perf-20261111/flush.out` and
`flush_probe.py` beside it.
