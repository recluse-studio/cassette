# The line between the Mac and the drive — trace, ledger and results (2026-11-11)

Model: Qwen3-4B on /Volumes/CassetteCartridge/LiveQwen4B, root blake3:af8dd48e….
Question: "What is the capital of France? Answer in one sentence."
Scratch, scripts and raw output: /Volumes/LaCie/drewwiberg-lacie/codex-runtime/cassette-trace-20261111/

Note on shared use: another Claude session ("LLM inference at conversational speed") is editing
pager.py/store.py in the checkout and running its own timed Qwen runs on the same drive. Timings
taken while both run are marked SPOILED and not used. RUNS.log records when my runs touched the drive.

## T0 — trace of the baseline (commit be4343f), three words — DONE

Run: `trace.py src … 3 64 base` → base.out, base.events.jsonl, base.summary.json.

Facts about the model as stored: 398 weight pieces, 8.05 GB at 2 bytes a number. One layer is
about 202 MB (three pieces of 50 MB, two of 21 MB, two of 5 MB, four of 5 KB); there are 36 layers
and one 778 MB word table used at both the start and the end of every word. Every word uses every
piece (the model is not built from specialist sections).

| | first word (loads everything) | second word | third word (SPOILED: other run started) |
|---|---|---|---|
| total seconds | 403.5 | 119.3 | 165.4 |
| waiting on the drive | 348.9 | 97.2 | 140.3 |
| re-checking the model's table of contents (once per piece read) | 38.9 | 13.2 | 13.2 |
| checking each piece's fingerprint | 6.2 | 2.0 | 2.0 |
| unpacking to the computing form | 3.8 | 1.2 | 1.2 |
| arithmetic and everything else | 2.5 | 4.6 | 7.1 |
| pieces read | 398 | 108 | 109 |
| bytes the pieces hold | 8.04 GB | 1.97 GB | 1.97 GB |
| bytes actually read from the drive | 9.70 GB | 2.42 GB | 2.42 GB |

What it shows:
1. 81-87% of a word is waiting on the drive, at about 23-25 MB a second.
2. 10% is re-reading and re-checking the same 484 KB table of contents on every piece read (0.12 s each).
3. Fingerprint checking is cheap (about 1.2 GB a second). It is not the problem.
4. Unpacking and arithmetic together are 6 s a word. With no drive wait a word would take about 6 s.
5. The drive is asked for 20% more than is needed: pieces are stored in 4 MB blocks, a block must be
   read whole to be checked, so neighbours share blocks that are read twice, and each 5 KB piece costs a
   4 MB read.
6. What is re-read each word is always the same: the last ten or eleven layers (25/26 to 35).
7. Memory: 12.2 GB held by the arithmetic library. System swap went from 2.9 GB to 5.3 GB during the run.
8. Drive pattern (iostat): reads through the cartridge image arrive as about 370 requests a second of
   56 KB each; the LaCie underneath does about 10 reads a second of 2 MB each.

## Ledger

| # | What I think is happening | Change | Prediction | Measured | Held? |
|---|---|---|---|---|---|
| H1 | The drive, not the Mac, sets the pace; what does not fit is re-read every word | none (trace) | most of a word is drive wait | 81-87% drive wait, 6 s arithmetic+unpack | yes |
| H2 | Stored weights can be shrunk with no loss, and unpacked far faster than the drive can deliver them | split each 2-byte number into its two bytes; deflate (stdlib zlib) the high bytes | maybe 25-30% smaller | 71% of size (ideal 67%); unpack about 900 MB/s on the high bytes = 1.8 GB/s of stored weights, one core | yes |
| R1 | raw LaCie vs image read speed | rawread.py | image is slower | SPOILED by the other session's 64-word run; to redo | — |
| H3 | A piece that does not fit is better kept packed in memory than sent back to the drive | pager: before dropping, pack the coldest pieces in place (zlib level 1 on high bytes); unpack only for the moment of use (src3/pager.py, about 25 lines) | at a 6 GB cache (model 8.05 GB stored) everything stays in memory; no drive reads after the first word | after6: 398 of 398 pieces held, 395 packed, 5.84 GB; words 2-4 read 0 bytes from the drive; same tokens. Round trip proved bit-exact on a real 49.8 MB piece (packbench.py). Timing SPOILED (other run overlapped, machine swapping) | works; timing to redo |
| H4 | (found, not predicted) macOS keeps its own copy of whatever Cassette reads | before6: other session's stored-width cache at the same 6 GB allowance | re-reads 2 GB a word at 23 MB/s, about 90 s | 2.5 GB "read" per word in 0.19 s; 3.2-3.6 s a word. The bytes came from the Mac's file cache, not the drive | prediction wrong; finding: Cassette's allowance is not the real memory limit. The Mac's file cache is a second, uncounted store. Honest tests must read with caching off |
| H5 | Swap growth comes from Cassette assuming the Mac is otherwise empty | none yet | — | `memory_profile()` returns `other_observed_bytes: 0` always; at 14:00 other software held about 17 GB (anonymous 6.8, compressed 7.5, wired 2.6) on a 24 GB Mac while Cassette admitted itself 17.2 GB. before6 (9.5 GB footprint): swap flat at 4.18 GB for the whole run. base (12 GB footprint): swap 2.9 to 5.3 GB | consistent; to confirm with one more pair |
| R2 | macOS can be told to drop its cache of one file | uncache.py (msync MS_INVALIDATE) | second read slow again | still 8 GB/s | failed; use fresh copies written uncached plus uncached reads instead |

Other session's measurements (their RUNS.log, quiet drive): reading inside the cartridge image 20-25 MB/s
against 73-89 MB/s on the LaCie directly; several readers at once give no gain inside the image; a
safe 4 KB write takes 0.20 s on the LaCie against 1.44 s inside the image. With their changes and
the full 17 GB allowance the whole model fits at stored width: 64 words in 426 s, 0.64 s a word.
| R1 | Reading the LaCie directly is faster than reading through the cartridge image | same model copied to a folder on the LaCie itself, read with caching off | faster | whole-model load 137 s (77 MB/s) against 342-404 s (23-25 MB/s) through the image; re-reads about 100 MB/s | yes, 3 to 4 times |
| H6 | Drew's suspicion: stored on the Mac it would not be much faster, apart from the drive | same model copied to the Mac's own storage, caching off, 6-6.5 GB cache | — | load 13 s; a word that re-reads 1.9-2.5 GB takes 3.2-4.1 s (0.5 s reading, 1.0 s fingerprints, the rest unpack and arithmetic) against 21.9 s from the LaCie directly and about 100 s through the image | the drive is nearly the whole difference; the arithmetic is the same either way |
| H3b | Packing costs more scratch memory than it saves if the biggest piece is packed | pack smallest pieces first; rejoin bytes with one stack instead of shifts | equal footprint to the unpacked run | both runs 9-10 GB footprint at a 6.5 GB cache | yes |
| **H3 final** | as H3 | patch in `support_docs/packed-residency-20261111.patch` | no drive reads after the first word | see below | **yes** |

## Result — packed pieces in memory, proven on the LaCie

Same model, same question, LaCie directly (folder `cart/` in the scratch area), every read with
caching off so macOS cannot help either side, cache allowance 6.5 GB (the model is 8.05 GB as
stored, so it does not fit), drive quiet for both runs.

| | before (pieces kept at stored size) | after (overflow packed in memory) |
|---|---|---|
| seconds per word after the first | 21.9 (4 words: 21.3-22.8) | 6.53 (63 words: 6.44-7.11) |
| read from the drive per word | 1.92 GB | 0 |
| pieces held in memory | 311 of 398 | 398 of 398 (363 packed) |
| first word (loads everything) | 137 s | 155 s (18 s of it packing) |
| process footprint | 9-10 GB | 9-10 GB |
| system swap during the run | flat (3.93 to 3.92 GB) | flat, then down (3.89 to 3.79 GB) |
| 64 words, whole run | about 1,517 s (137 + 63 x 21.9, projected from 5 words) | 573 s, measured |
| text | first 5 words match the baseline | all 64 words match the morning baseline exactly |

Through the cartridge image, where the model actually lives today, the "before" column would be
about 86 s a word (1.92 GB at 23 MB/s), so the gain there is about 13 times. That figure is
calculated from the trace, not run, because macOS now holds the image's files in its own cache
and cannot be told to let go without an administrator password.

What the change is: when memory fills, Cassette no longer sends the coldest piece back to the
drive. It packs pieces where they sit (each 2-byte number is split into its two bytes; the high
bytes are deflated with the standard library's zlib, the low bytes kept as they are). The pair is
the same bits in 72% of the space. A packed piece is unpacked only for the moment it is used
(about 1.1 GB of stored weight a second on one core). Only when everything is packed and memory
is still short does a piece go back to the drive. No number is changed: the round trip was
checked bit for bit on a real piece, the test compares outputs to the last digit, and the
64-word text is identical.

Limits, stated plainly:
- It helps only when the model as stored is bigger than the memory allowed. With the other
  session's stored-size cache and the full 17 GB allowance Qwen3-4B fits outright and runs at
  0.64 s a word; packing is not used then and costs nothing.
- When the model is more than about 1.4 times the allowance, pieces still go back to the drive,
  but 1.4 times more of the model stays in memory than before.
- Each word pays about 5 s to unpack 7 GB. That is the price of not waiting on the drive.

Status of the code: the patch is tested on a private copy of the other session's current files
(6 tests pass in test_l02_native, test_l03_execution, test_s13_pager; the existing memory test is
extended to run a packed cache and check that nothing is re-read and outputs do not move). It is
NOT applied to pager.py in this checkout, because the other session's changes to the same file are
uncommitted. It applies cleanly on top of them (`git apply --check` passed at 15:20).

## Swap

Finding: Cassette's memory check never looks at what else is running. `memory_profile()` always
reports zero for other software. On this 24 GB Mac it grants itself 17.2 GB while other software
held about 17 GB. Runs whose footprint stayed at or under 10 GB left swap flat (before6,
lacie-before65, lacie-after65-64, mac runs). Runs at 12 GB (base trace) grew swap by 2.4 GB, and
two 10 GB runs at once grew it by 4 GB. So the swap growth is Cassette's doing, by over-granting,
and the specification's rule is being broken. Not yet fixed.

Second finding: macOS keeps its own copy of every file Cassette reads. That copy is not counted
in Cassette's allowance. It is why a "6 GB" run took 3.5 s a word from a 23 MB/s drive (H4).

## What to try next, in order

1. Take the cartridge out of the disk image and keep it in a folder on the LaCie itself.
   Measured: reads 3 to 4 times faster (77-100 against 23 MB/s); safe writes 7 times faster
   (0.20 against 1.44 s, other session). Nothing else touches every drive operation like this.
   Larger models: every piece that has to be fetched arrives 3 to 4 times sooner.
2. Store the packed form on the drive at prepare time. Each byte that crosses then carries 1.4
   times more model, the first load is 28% shorter, and the 18 s of packing at load disappears.
   Larger models: this is where it pays most, because most of a 60 GB model can never be in memory.
3. Make the memory check count the rest of the Mac, and read with caching off. Fixes the swap
   rule and makes the allowance mean what it says.
4. Unpack the next pieces in the background while the current one is being used (the order is
   known). Expect the 5 s unpack per word to fall to 1-2 s on Qwen3-4B.
5. One pass through the drive serving several questions at once: load each piece once, apply it
   to every waiting question. The drive cost per word divides by the number of questions, and
   each answer is computed exactly as it is alone. Worth it only when the drive is the limit.
6. Stop paying 4 MB of reading for a 5 KB piece and stop reading shared blocks twice (20% of
   re-read bytes in the trace).

Expected on a model built from specialist sections (Qwen3-30B-A3B, about 61 GB as stored, 128
specialists per layer of which 8 are used per word): only about a tenth of the model is touched
per word, so the question becomes which specialists are in memory. Items 1 and 2 cut the cost of
each miss by roughly 5 times together; packing in memory (this result) lets about 1.4 times more
specialists stay resident, which matters most if a few specialists do most of the work. How
unevenly they are used on real questions has not been measured and decides the outcome. I have
not sized DeepSeek V4.1 Flash; the same reasoning applies with its own numbers.

## Housekeeping

Kept on the LaCie in the scratch area: the scripts, every run's output, RUNS.log, the code
snapshots (src, src2..src6) and `cart/LiveQwen4B` (7.6 GB uncached copy of the model, needed to
repeat the LaCie-direct runs; remove once item 1 is decided). The 7.6 GB copy on the Mac's own
storage was removed at 15:20 after its runs.
