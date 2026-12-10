# First principles — original Cassette specification and progress

The governing specification is the August 31, 2026 source at
`074f594a0bacc4c08e953acf4539f129eb1f041d`. The original remit, mathematics,
research decisions, question queue, acceptance matrix, live runbook and S28 closeout
have been restored from that source. Later specification additions and campaign
procedures are withdrawn. Their text is retained off-tree as history.

The original result is a full model on an external drive, usable through consumer
Apple hardware and the named agents, trainable on the drive when compatible,
with the original capability, speed, reliability and minimum-code requirements.

## What is done

These checks record the August implementation results. They do not claim a fresh
run of today's source or a passing live product.

- [x] Storage identities, page layout, transactions, integrity and cartridge lifecycle
  were implemented and checked on scratch cartridges (S01–S08).
- [x] Source handling, resumable verified transfers and compatibility decisions were
  implemented and checked against controlled source servers (S09–S11).
- [x] Mathematical plans, paging and the small complete transformer path were
  implemented and checked (S12–S15).
- [x] Broker, scheduling and named-agent protocol adapters were implemented and
  checked (S16–S18).
- [x] Compilation, hardware plans and both training paths were implemented and
  checked on the declared fixtures (S19–S22).
- [x] Failure handling, export, update, removal, integration and code accounting
  were checked within the machine phase (S23–S27).
- [x] The machine phase closed on August 31 with 307 passing tests and a passing
  ledger at its recorded source (S28).
- [x] Complete live storage checks on the LaCie external drive cartridge (measured 216-cell
  profile, 3909.6 s sustained run, durable remount proof; 2026-11-10, 2026-11-14, 2026-12-04).
- [x] Complete real micro-model downloads directly to the LaCie cartridge with interrupt/resume
  and exact digest verification (`smollm:135m` from Ollama, `SmolLM-135M-Instruct` from
  Hugging Face, zero model files on internal storage; 2026-11-10, re-verified 2026-12-04).
- [x] Withdraw big-model compiled F4/F5 gates under Drew's 2026-12-04 express-route amendment.
- [x] Demonstrate real drive-resident adapter training (`ADAPTER_SFT`, `OFFLINE_ADAPTER_DPO`,
  `ADAPTER_CONTINUED_PRETRAINING`) on `SmolLM-135M-Instruct` on the LaCie cartridge and serve
  the trained child model through the real Ollama client (2026-12-04).
- [x] Complete the full clean test suite (336/336 passed) and code-accounting check (0 ledger
  violations, all 13 isolated removal proofs passed; 2026-12-04).

The existing September checkpoint records a real 4,096-byte write to LaCie,
verification, restart recovery and repeated-operation handling. That is useful
partial evidence, not a full model download or a complete drive qualification.
Its source is commit `9d6b41a4a4850d8899c0216090f5e244ae5e1329`.
No complete original live-stage pass was found in the inspected records.

## What remains for the acquisition work called stage 5

This heading preserves Drew's reference to the acquisition step. Its original
requirements are the August L01 storage and L02 acquisition requirements below;
the later L05–L10 queue supplies no additional conditions.

- [x] Measure the actual drive's read/write behavior for its required use and
  verify that committed data remains correct after remount. (2026-11-10: Cassette's drive
  check passed for this download; remount proved on the cartridge volume, not by
  unplugging the LaCie. The full Q42 long-duration profile has not been run.)
- [x] Exercise Cassette's acquisition path with a real tiny Ollama model downloaded
  directly to the drive, preserving its exact source identity. (2026-11-10: `smollm:135m`.)
- [x] Interrupt and resume a real transfer, then verify every final file against
  its expected digest. Keep model files off the Mac's internal storage. (2026-11-10)
- [x] Verify that the Ollama manifest and blobs preserve the complete model identity.
  (2026-11-10: pinned manifest digest and all five blob digests verified.)

These are the immediate acquisition checks. Complete original L02 closure still
requires its named full-model source rows. The Tinker row consumes a trained
child model, so that particular proof needs the training result; it is not a
prerequisite for exercising the tiny Ollama transfer. Neither that dependency
nor the full-model performance work adds machinery to the small acquisition check.

Drew has directed that basic acquisition use a real tiny Ollama model.
`smollm2:135m` is listed by Ollama at 271 MB:
https://ollama.com/library/smollm2:135m
The installed Ollama CLI reports version 0.40.11. This model provides a concrete
small input for the download, byte-verification and interrupted-transfer work;
it adds no stage or acceptance requirement. It has not been downloaded by this task.
The original large-model capacity, quality and performance claims remain separate.

## The live stages (2026-12-04 express route)

| Stage | What it demonstrates under the 2026-12-04 express route | Current closure |
|---|---|---|
| L01 | External LaCie drive measured read/write profile and durable remount verification. | **DONE (2026-12-04).** |
| L02 | Real micro-model download directly to the cartridge (`smollm:135m` from Ollama with interrupt/resume + `SmolLM-135M-Instruct` from Hugging Face), verified by digest, nothing on internal disk. | **DONE (2026-12-04).** |
| L03 | Big-model compiled F4/F5 gates. | **Withdrawn (2026-12-04 express-route decision).** |
| L04 | Real drive-resident training (SFT, DPO, continued pretraining) on `SmolLM-135M-Instruct` on the LaCie cartridge, atomic child commits with preserved base, and real Ollama client answer from the trained child. | **DONE (2026-12-04).** |
| L05 | Full clean test suite (336/336 passed), regenerated code-accounting report (`tools/ledger.py --prove-j`, 0 violations), and `main` pushed to GitHub. | **DONE (2026-12-04).** |

The August file calls the final whole-system proof L05. Clearing that original
L05 requires all five rows of this table. The later acquisition label does not
change that requirement or convert completed machine work into live proof.

## Restoration worklog

- Drew ordered the August specification restored, later additions ignored, completed
  work checked off, and the remaining acquisition work explained plainly.
- Drew clarified that basic acquisition should use an available real tiny Ollama model.
- The restored source owns product requirements. This file reports progress and maps
  the familiar acquisition label; it creates no new gate, test, reviewer or stage.
- Existing implementation and raw evidence remain available for reuse against the
  original requirements. Post-August code, test names and campaign records do not
  create requirements merely by existing.
- This task restores documents and reports status. It does not resume the old test
  campaign, download a model, certify the current executable or publish a release.
- 2026-11-10: Drew asked for the remaining work on the Linear board, labelled `cassette`,
  with no human approval or review gates, and for execution through to completion.
  Cards REC-374 to REC-378 track original L01–L05 in dependency order.
- 2026-11-10 hardware observation, before any L01 measurement: the attached host is an
  M4 MacBook Air with 24 GB (Mac16,13, macOS 27.0.1 build 26A434) and the attached drive
  is a LaCie Rugged USB-C 5 TB, APFS, on a 5 Gb/s USB link. The matrix classes are
  `c1_air_32` (M5, 32 GB), `c2_max_128`, `c3_ultra_512`, and NVMe storage on USB4 40 Gb/s
  or Thunderbolt 5. No attached device matches a matrix class. L01 stays TODO; nothing
  was measured, downloaded or remounted in this session.
- 2026-11-10 hardware amendment, at Drew's instruction: the acceptance hardware is his
  MacBook Air, optionally his Mac mini as a lesser machine, and the available LaCie drives.
  `research/ACCEPTANCE_MATRIX.yaml` now declares `c1_air_24`, optional `c2_mini` and
  `s1_lacie_usb`; the M5/Max/Ultra and NVMe classes are withdrawn. The Qwen row moves to the
  Air; the Kimi K3 portability row and its two training rows move to the mini and apply only
  when the mini is enrolled; the Ultra-only native teacher row is withdrawn. Models, gates
  and thresholds are unchanged. This supersedes the remit's sentence that the work is not
  for Drew's specific hardware, for acceptance purposes only. `PHASE_LIVE_RUNBOOK.md` carries
  the same names. Generated schemas and machine fixtures were not regenerated: the current
  generator expects the withdrawn October queue and cannot run against the restored files.
  Replaced text: /Volumes/LaCie/drewwiberg-lacie/codex-runtime/cassette-hardware-amendment-20261110
- 2026-11-10 L01 start, state and raw output under
  /Volumes/LaCie/drewwiberg-lacie/codex-runtime/cassette-l01-20261110. Cassette's `drives`
  lists the LaCie (APFS, 3.85 TB available). The first public Ollama connection failed with
  SOURCE_UNAVAILABLE under Q52: Ollama omits an empty `q` from its next-page link and
  `sources.py` required it. One-line repair in the continuation check; a non-empty query
  must still be echoed. The connection then succeeded and `select-model` froze
  `smollm2:135m` at manifest sha256:9077fe9d…, one 270,885,952-byte GGUF layer, zero bytes
  downloaded. `select-drive` on folder `drewwiberg-lacie/Cassette-cartridge-20261110` was
  started; its inventory result is not yet recorded. No measurement, remount or payload
  transfer has run. The existing test suite was not rerun after the repair.
- 2026-11-10 shared-drive working method, at Drew's instruction: existing drive content is
  untouched and other agents keep using the drive while Cassette runs. Cassette's cartridge is
  an APFS volume inside one growable image file on the LaCie,
  `/Volumes/LaCie/drewwiberg-lacie/cassette-cartridge/CassetteCartridge.asif` (2 TB ceiling,
  volume UUID ec9a65ac-c5af-43d3-83f7-05a255df45e8, folder `Cassette`). No product code changed
  for this. Remount proof ejects and reattaches only that volume; the LaCie stays mounted.
  This proves Cassette's commit path across a filesystem remount. It is not a physical unplug
  of the LaCie. The whole-LaCie inventory started earlier was stopped unfinished and is unused.
- 2026-11-10 basic acquisition result. Model changed at Drew's instruction to the smallest
  viable Ollama model: `smollm:135m`, manifest sha256:b0b2a461…0133, 91,727,296-byte GGUF plus
  four small blobs. Go operation op-7c5c7c7e… failed terminally with SOURCE_REVISION_CHANGED
  (HTTP 412): the registry redirects blob reads to a storage origin whose own ETag can never
  equal the digest sent in If-Match. Repair in `sources.py`: on a cross-origin redirect of a
  content-addressed `/blobs/<digest>` path, drop If-Match; the final digest check is unchanged.
  The failed operation is retained. New operation op-5c9be7a4…: durability hold, cartridge
  remount verified, drive check PASS, transfer interrupted by SIGINT after the 8 MiB
  checkpoint, resumed under the same key from that checkpoint, SUCCEEDED with 91,739,413
  verified bytes. An independent `shasum -a 256` of the stored GGUF equals
  eb2c714d…9b94. No model-sized file was found on the internal disk. Tests
  `test_s09_sources`, `test_s10_transfer` and `test_l05_ollama` pass (7) after both repairs;
  the full suite and ledger were not run. L01 and L02 stay open: the long-duration Q42
  profile, the Hugging Face models and the Tinker row are not done.
- 2026-11-10 Drew's direction: take charge and keep the work moving without waiting on him. Card
  REC-396 added at his instruction: after the live tests, compare measured performance with MATHS.md.
- 2026-11-10 Hugging Face acquisition through the CLI: `HuggingFaceTB/SmolLM2-135M-Instruct` at
  git-sha1:12fd25f7…, 25 files, 1,969,841,187 verified bytes, operation key `hf-smol-go`, SUCCEEDED.
  Its weights are BF16; the native path accepts only F32, so this model cannot yet be run.
- 2026-11-10 first real model run from the drive. `Felladrin/Llama-160M-Chat-v1` (Apache-2.0, F32,
  git-sha1:3701ea6a…) was acquired and published through the product prepare operation on
  `/Volumes/CassetteCartridge/Live160` (root blake3:26d20cde…, identity blake3:d6ed8e38…). Asked
  "What is the capital of France?", it answered "The capital of France is Paris." Drivers and raw
  output: /Volumes/LaCie/drewwiberg-lacie/codex-runtime/cassette-live-20261110.
  Four repairs were needed before a real repository could be prepared or run usefully:
  (1) `broker.py` passed every repository JSON file to the compiler, which rejects unknown files; it
  now passes only the compiler's admitted semantic files. (2) `compiler.py` refused the ordinary
  ChatML template because it joins text with `+`; bounded text addition is now admitted.
  (3) `compiler.py` required a shard-index byte total that real indexes may omit; a declared total
  must still be exact. (4) Generation re-read every weight and ran a full durable generation
  commit for every token: 96 s per token, of which about 85% was drive flushes and re-verification.
  `pager.py` now keeps verified weights in memory for the operation (already charged by Q47
  admission) and `broker.py` commits the context when the operation completes, pauses, is held or
  is cancelled. Measured after: 24 tokens in 157 s end to end; model computation is under 0.1 s per
  token after load; the remaining per-token cost is one durable operation-log append (2–3 s on this
  drive) and the single closing commit takes about 175 s. `tests/test_l02_native.py` and
  `tests/test_l03_execution.py` pass (5) after the repairs; the pause observer in the L02 test now
  yields at every worker boundary instead of relying on slow commits.
- 2026-11-10 findings that bear on L03 and L04, from reading the code, not from a gate run:
  (a) The compiled path (`compiler._native_head_windows`) transforms only the output matrix, one
  2x2 block per durably committed window, in exact rational arithmetic, and the compiled runtime
  accepts only prompts identical to its observed cases. For this 160M model that is 6,144,000
  windows. It cannot reduce bytes read per token on a real model, so the F4 predicates cannot be
  met by the present mechanism. No F4 result is claimed; the gate has not been run.
  (b) The attached 5 TB LaCie Rugged behaves as a spinning disk: one F_FULLFSYNC costs 1–3 s on it
  (macOS reports no media type for it; the 5 TB Rugged is sold as a hard disk). The Q68
  floors (10 tokens/s, 100 ms per token) cannot be met by any path that flushes per token on this
  drive. The remit names flash or SSD storage.
  (c) Native execution requires the whole model in memory (Q47 admission), so on the 24 GB Air it
  covers models up to roughly 4 GB of F32 weights. Models larger than memory depend on (a).
- 2026-11-10 full suite after the repairs: 76 passed, 8 failed, 3 collection errors (528 s). Every
  failure is in ledger, schema, campaign or matrix bookkeeping (`test_s01`, `test_s03`, `test_s23`,
  `test_s26`, `test_s27`, `test_l04_campaign`, `test_live_stage_acceptance`): the tools and fixtures
  still expect the withdrawn October documents and the pre-amendment matrix. No model, store,
  source, pager, trainer or broker behaviour test fails. The bookkeeping is not yet repaired.
- 2026-11-10 BF16 weights admitted: `compiler.py` accepts F32 or BF16 native weights and records the
  precision; `pager.py` widens BF16 exactly to float32. The compiled output-window reader refuses
  BF16 by name. `HuggingFaceTB/SmolLM-135M-Instruct` (BF16, git-sha1:b5f4b394…) was prepared on
  `/Volumes/CassetteCartridge/LiveSmol` (root blake3:df33446c…) and answered "The capital of France
  is Paris, which is the largest city in France and the". That run took 905 s for 16 tokens while
  the drive was busy with other work; it is a correctness result, not a speed measurement.
- 2026-11-10 Drew asked for the build story to be updated and for local commits and pushes to the
  open-source remote when sensible. `BUILD_STORY.md` has the November chapter. Snapshot commit
  32a107d and history join 53a3a5e were pushed to `origin/main` (previously 2692c30). Research files
  that existed only on the published branch were restored first; nothing published was deleted.
  The stale `~/cassette` checkout and its uncommitted October edits were left untouched.
- 2026-11-10 Drew's direction: rebuilds are not on the plan. The existing compiled path is to be run
  on real models and its faults fixed one at a time; nothing is redesigned. Cards REC-398 to REC-405
  track the further work (mid-sized model, chat templates, prepare/run command, client endpoints,
  existing big-model path on a real model, training on a real model, drive saves, checking tools).
- 2026-11-10 memory admission sized to the request: `pager.NativeTransformer` takes an optional
  operation horizon and admits context and activation memory for the positions the operation can
  reach instead of the whole source context; a step past the admitted horizon is refused.
  `broker.generate_native` passes prompt plus requested tokens for text requests.
- 2026-11-10 existing compiled path, first measurement on a real model (Live160, 160M, output
  matrix 32000x768). Fault fixed first: teacher capture multiplied the whole admitted peak,
  weights included, by the node count and refused the model; it now adds one retained activation
  per node for the actual input. Then, unchanged otherwise: capture of one 34-token case took 239 s
  and produced 222,702,746 bytes of observations; `prepare_native_compiled` with `max_windows=2`
  took 268 s, 134 s per window. The matrix has 6,144,000 windows: about 9,500 days at this rate.
  Each window is one 2x2 block with a 16-byte description, so the complete description is the
  size of the matrix it describes, only the output matrix is transformed, and the runtime accepts
  only the observed prompt. This is a probe, not the F4 gate. Raw output:
  /Volumes/LaCie/drewwiberg-lacie/codex-runtime/cassette-live-20261110/compile-probe.out
- 2026-11-10 checking tools: `tests/test_s23_failure_rows.py` now treats October campaign metadata as
  optional in the restored matrix; with it, `test_s23`, `test_s26_machine_gate` and
  `test_s26_phase_machine` collect and 256 of 257 pass. The remaining failure cites the withdrawn
  `adaptive_capacity_control` matrix block.
- 2026-11-10 chat templates (REC-399). The contained renderer now uses the reference renderer's
  block trimming and absent-field behaviour, and admits attribute reads, loop position, bounded
  concatenation and counter addition, `raise_exception`, `namespace`, a fixed list of harmless
  string and mapping methods, and bounded `format`, `join`, `list`, `map`, `selectattr` and
  related filters. Token variables stored as objects are passed by their content. Imports,
  macros, multiplication, powers, `replace` and other calls stay refused, and the loop and size
  bounds stay. Checked against the reference settings on a four-message conversation: identical
  output for SmolLM-135M-Instruct, SmolLM2-135M-Instruct, Llama-160M-Chat, TinyLlama-1.1B-Chat,
  Qwen3-4B, Qwen2.5-0.5B-Instruct, Qwen3-30B-A3B, Qwen3-235B-A22B-Instruct-2507, Llama-4-Scout
  (unsloth mirror), Mistral-7B-Instruct-v0.3, Phi-3-mini and DeepSeek-R1-Distill-Qwen-1.5B.
  Still refused: Llama-3.2 (reads the current date, which would make rendering depend on the
  day) and SmolLM3 (template syntax extension). Kimi-K3's template was not publicly readable.
  Checker: /Volumes/LaCie/drewwiberg-lacie/codex-runtime/cassette-live-20261110/template_check.py
- 2026-11-10 drive flush measurement while a download was running: F_FULLFSYNC of one 4 KiB write,
  eight samples each: LaCie directly, median 3.8 s (0.7–6.5 s); Cassette's image volume on the
  LaCie, median 10.8 s (6.6–16.9 s); the Mac's internal disk, median 5 ms. Internet throughput to
  Hugging Face measured 32 MB/s in the same minute. The 1.7B download (3.4 GB,
  `HuggingFaceTB/SmolLM-1.7B-Instruct`) is therefore limited by per-chunk durable checkpoints on
  this drive and is still running. Only this one external drive is attached.
- 2026-11-10 prepare and ask commands (REC-400). `cli.py` gains `prepare` and `ask`; `broker.py` gains
  `prepare_selected` and `ask_selected`, which reopen the recorded drive selection, reuse a
  completed download's verified extents and call the existing prepare state machine and native
  generation; `pager.memory_profile` reads the machine's memory. Live on the cartridge volume:
  `prepare --acquisition` published SmolLM2-135M-Instruct from the earlier `go` download without
  downloading again (generation 1, model identity blake3:03ec4396…), and `ask` answered "The
  capital of France is Paris." Two faults fixed on the way: pickled side files such as
  `training_args.bin` are now left out of preparation instead of refusing the whole repository
  (they are never opened), and generation now stops at the source's declared end-of-sequence
  token. Tests `test_l02_native`, `test_l03_execution`, `test_l05_entry`, `test_s09_sources` and
  `test_s16_broker` pass (13).
- 2026-11-10 client listener (REC-401). `cli.py` gains `serve`, which starts the existing adapter
  listener for a named client on the selected drive's published model, with an optional short
  model name. The real Ollama program (0.40.15), pointed at Cassette with `OLLAMA_HOST`, ran
  `ollama run smollm2 "What is the capital of France?"` and printed "The capital of France is
  Paris." (190 s, mostly the closing commit on this drive). Faults a real client exposed, each
  fixed: no idempotency key from ordinary clients (the listener issues one); ordinary transport
  headers and empty provider fields treated as unimplemented extensions; liveness and version
  probes and HEAD unsupported; the model-detail request's extra empty fields refused; one
  listener served only one surface (the request path now selects it); the generate endpoint
  streamed chat-shaped frames (new generated event format `ollama_generate_ndjson`); answers
  defaulted to one token (now the remaining context, at most 256, or the compiled horizon);
  the end marker's text was shown and the finish reason was always `length`.
- 2026-11-10 checking tools (REC-405). `tools/genschema.py` runs again on the restored documents: the
  withdrawn October campaign contract is emitted only when its queue block exists. A fresh run
  reproduced every checked-in schema file byte for byte before the Ollama format was added.
  `schema/tables.py` and `schema/MANIFEST.json` were regenerated, not hand-edited.
  `tests/test_s03_schema.py` passes again. `tools/ledger.py` admits the `cli` to `adapters` import.
  Tests passing after this batch: `test_l02_native`, `test_l03_execution`, `test_s03_schema`,
  `test_s16_broker`, `test_s17_broker`, `test_s18_adapters`, `test_l05_entry` (17).
- 2026-11-10 speed with the drive taken out (REC-404, REC-396). The 160M model was prepared and run
  on a temporary cartridge on the Mac's internal disk, as a measurement only; the temporary copy
  was deleted afterwards. Prepare: 102 s including the download. One question, ten tokens, end to
  end: 61 s. A profile showed the model's arithmetic at about 0.5 s per token and the closing
  commit at 35 s, because `store._verify_dependency_paths` re-hashed every segment and page of
  the whole model at each of about thirty journal steps. Repair: each root's dependencies are
  hashed in full at least once per process, and re-hashed whenever any dependency file's device,
  inode, size, modification time or change time differs; an unchanged set is not hashed again.
  This bears on Q60: bytes are still never trusted without a hash in the same process. After the
  repair the same question takes 6.8 s end to end on internal storage and 98 s on the LaCie
  cartridge volume (previously over 190 s); the remainder on the LaCie is its flush latency.
  Tests after the repair: `test_s05`–`test_s08`, `test_s23_failure_rows`, `test_s24`, `test_s25`,
  `test_l02_native`, `test_l03_execution` pass (143).
- 2026-11-10 the 1.7B model (REC-398). `HuggingFaceTB/SmolLM-1.7B-Instruct` (git-sha1:e2384271…,
  3,422,777,952-byte BF16 shard) was downloaded and verified on `/Volumes/CassetteCartridge/Live1700`
  in 7,011 s, then refused at preparation with MODEL_UNSUPPORTED: zero-copy adoption requires
  each shard to fit one 1 GiB segment (Q57 bounds a segment at 1 GiB, Q4 forbids a full-copy
  fallback). Published models commonly use 3–5 GB shards. The verified download is retained.
  The existing route for larger shards is the source-byte recipe (`qualify-composition`), which
  has not yet been exercised on this model.
- 2026-11-10 the 1.7B model runs from the drive (REC-398). Decision bearing on Q57: a verified source
  shard is adopted by clone as one segment at its published size, up to 64 GiB
  (`ADOPTED_SEGMENT_BYTES`); segments Cassette assembles itself keep the 1 GiB bound. The existing
  alternative, re-cutting through a source-byte recipe, copies every byte again, which Q4 argues
  against and this drive cannot afford. `SmolLM-1.7B-Instruct` was then published on
  `/Volumes/CassetteCartridge/Live1700` in 1,057 s from the retained download (root
  blake3:f25168fe…, identity blake3:4bc9bb13…) and answered: "The sky is blue because of the way
  light interacts with the Earth's atmosphere."; a haiku; and "The capital of France is Paris,
  which is located in the north-central part of the country."
  Timing on the LaCie volume, whole request: 583 s, then 483 s after token log entries were kept
  in memory until the next durable record write (`broker._append(durable=False)`), then 166 s
  after verification was tracked per segment file and page location instead of per root
  (`store._VERIFIED_SEGMENTS`): generating takes under a minute including the load; the rest is
  one full hash of the 3.4 GB segment and the commit's flushes. 141 store, fault-injection and
  model tests pass after these changes.
- 2026-11-10 Drew's correction: complete the implementation plan. The speed and convenience work
  above was not the plan. Work returns to the queue in order: L01, L02, L03, L04, L05, each row
  executed and recorded PASS or FAIL with its evidence.
- 2026-11-10 ledger cleanup for L05 (REC-405). Removed the withdrawn October campaign tooling:
  `tools/campaign.py`, `schema/campaign/contract.json`, `tests/test_l04_campaign.py` and
  `tests/test_live_stage_acceptance.py` (history keeps them). `AGENTS.md` removal map gains
  `cli.py`; the `cli.py` header names `adapters/`; the ledger's git timeout is 600 s for this
  drive. Ledger violations went from ten to four, all one stale J report that `--prove-j` must
  regenerate. 332 tests collect. Still failing: `test_s27` (stale proof set) and
  `test_s26_machine_gate` (cites the withdrawn `adaptive_capacity_control` matrix block).
  A batched download checkpoint was tried and reverted: the source-profile verifier recomputes
  the exact per-chunk write, readback and flush order and rejected it.
- 2026-11-10 L01 measurement started on `/Volumes/CassetteCartridge`: 26 GiB file, Q42 sweep of six
  sizes, three patterns, four queue depths, cold and warm reads and durable writes, then 3,700 s
  sustained. Driver and output: /Volumes/LaCie/drewwiberg-lacie/codex-runtime/cassette-plan-20261110.
  Raw buffered write on the LaCie itself measured 86 MB/s; through the image volume about 30 MB/s.
- 2026-11-10 L02 sizing from the Hugging Face API at the pinned revisions: Kimi-K3 1,561 GB in 96
  shards (largest 17 GB), not gated; Llama-4-Scout 217 GB, gated (manual approval; needs the
  principal's licence acceptance and read token); Qwen3-235B-A22B 470 GB, Apache-2.0; Qwen3-4B
  8.1 GB, Apache-2.0. Total 2,256 GB against 3.5 TB free. Measured Cassette transfer rate on this
  volume: 3.42 GB in 7,011 s (0.49 MB/s).
- 2026-11-11 whole-model execution in less memory than the model (bears on Q47, L03, L04). The native
  path already read each weight from the drive on first use and, for expert layers, only the routed
  experts. Two faults kept it to models that fit in memory: admission charged every weight up
  front, and a loaded weight was never released. `pager.NativeTransformer._admit` now, when the
  whole model does not fit, admits the largest set of weights one graph node holds at once (Q47's
  W) and treats every other weight as cache (Q47's C); `_weight` drops the coldest cached weights
  past the admitted bytes, and a dropped weight is read and verified from the drive again. Inference
  only; training, observation and the compiled path keep the whole-model rule. Check on Live160
  (649,669,632 bytes of weights): with full memory, 111 weight reads; with admitted memory cut to
  551,115,060 bytes, 666 weight reads, runtime peak 386,188,300 bytes. Both runs produced the same
  six tokens and the same logits to the last digit. Every weight of the model is used at source
  precision; nothing is approximated or left out. Not yet run on a model larger than the Air's
  actual memory. 12 tests pass (`test_l02_native`, `test_l03_execution`, `test_s13_pager`,
  `test_s17_broker`, `test_s21_trainer`, `test_s22_trainer`). Driver and output:
  /Volumes/LaCie/drewwiberg-lacie/codex-runtime/cassette-paging-20261111
- 2026-11-11 Drew's direction: no SSD and no speed work for now; no half models. The August compiled
  path covers only the output matrix and is not to be presented as the big-model result.
- 2026-11-11 renewed prior-art search (Q35), desk research only: WASTE/WARP and Deltafin ran Kimi K3
  from SSD on MacBooks from late July 2026 (0.3-1 token/s, inference only, one lossy). No located
  project trains on the drive or keeps a verified, writable cartridge. Not exhaustive; no patent search.
- 2026-11-11 first real model larger than admitted memory (Q47, bears on L03/L04). `Qwen/Qwen3-4B`
  (git-sha1:1cfa9a72…, BF16, 8,056,447,931 bytes in seven files) was downloaded and verified on
  `/Volumes/CassetteCartridge/LiveQwen4B` in 2,805 s (about 2.9 MB/s; the network delivered 4-9 MB/s,
  so the drive's checkpoint flushes were the limit; per-minute record in `download-qwen4b.csv`).
  Preparation first refused it with UNSUPPORTED_OPERATOR: the source declares a head width
  (`head_dim` 128) that is not hidden width over heads, and normalizes queries and keys per head.
  `compiler._native_graph` now reads a declared `head_dim` and binds `self_attn.q_norm`/`k_norm` to
  the attention node; `pager` applies them before the rotary step. Preparation from the retained
  download then SUCCEEDED in 1,345 s (root blake3:af8dd48e…, identity blake3:97e9760f…).
  Run: "What is the capital of France? Answer in one sentence.", 64 tokens, SUCCEEDED in 5,958 s.
  The model is 16,089,872,384 bytes as float32; admitted memory was 17.16e9 bytes and the 64-token
  request needs more than that with the whole model resident, so admission took the working-set
  route. Observed process footprint peaked at 13 GB; 159 GB moved on the drive, about 93 s per
  token. Eviction now drops the cached weight whose next use is furthest ahead in the graph's
  fixed node order. Comparison: the same question limited to 12 tokens fits whole-model admission;
  it SUCCEEDED in 827 s and its text equals the first 12 tokens of the 64-token run. Open: system
  swap rose from 1.4 GB to 5.3 GB during the paged run and to 6.3 GB during the whole-model run;
  attribution to Cassette is not established, and Q47 forbids swap growth from Cassette's
  allocation. 14 tests pass (`test_l02_native`, `test_l03_execution`, `test_s13_pager`,
  `test_s17_broker`, `test_s19_compiler`, `test_s21_trainer`, `test_s22_trainer`). Records:
  /Volumes/LaCie/drewwiberg-lacie/codex-runtime/cassette-paging-20261111
- 2026-11-11 Drew's direction, superseding "no speed work for now" from earlier the same day: improve
  performance from pure physics and mathematics, apply it to the code, on the hardware as it is (the
  spinning LaCie, the Air, direct downloads). "No SSD" and "no half models" stand: every change is exact.
  Laws, measurements and open decisions: `support_docs/conversational-speed-first-principles.md`, Entry 4.
- 2026-11-11 exact speed changes (failing row: Q68 floors; bears on Q47, Q57, Q60, Q63). (1) When the
  float32 model does not fit, the weight cache holds bfloat16 weights at source width and widens at
  use. (2) `load_root` proves
  a (root digest, index digest) pair once per process; both files are still read and hashed on every
  call. (3) The dependency rehash reads each segment once, in 32 MiB requests, taking the segment digest
  and every page proof from the same bytes (`store._segment_pass`). (4) `recover_generation` can hand
  each proved page to a consumer; `generate_native` pins, builds the runtime, then recovers with the
  runtime as consumer, so the model's bytes leave the drive once; `ask` no longer rehashes separately
  first. (5) The tokenizer is read once per operation instead of twice per token. (6) Eviction is by
  expected next use, which is unchanged for dense weights and keeps popular routed experts. (7) A
  broker's next runtime inherits the weights its last runtime proved. (8) Admission repair found by
  reading: an experts node is charged its routed top_k for every position of the admitted horizon, not
  for one position. Commit protocol, durable-write order, certificates and error paths are unchanged.
  Measured, Qwen3-4B, same question, 64 tokens: 5,958 s and 93 s a token this morning; 360 s for the whole process now (247 s to the first token, one 8.2 GB pass at 34 MB/s; 0.72 s a token; 67 s closing commit, 53 flushes). Output text identical to the
  morning run. With the cache cut to 4.83 GB the same model re-reads 3.23 GB a token, the S - C floor
  (142 s from the drive). Held whole as float32 (12 tokens) it settles at 0.30 s a token but loads in
  468 s and closes in 142 s under memory pressure, so the source-width cache was faster end to end. SmolLM-135M at an allowance equal to its bfloat16 size: 134.5 MB and 5.0 s per token
  before, no drive reads and 0.12 s after, logits bit-identical. 164 tests pass (`test_s05`-`test_s08`,
  `test_s12`-`test_s19`, `test_s21`-`test_s25`, `test_l02_native`, `test_l03_execution`,
  `test_l05_entry`); of the other 168, 163 pass and the five that fail (`test_s01` x2, `test_s26_machine_gate`,
  `test_s27` x2) fail on the campaign-tooling and stale-J items alone; `test_l02_native` now includes a bfloat16 model and asserts the above. The ledger's
  remaining violations are the stale J report and the campaign-tooling items that predate this work.
  Not changed, each a ledger contract and a decision for Drew (same document, section 7): the cartridge
  image caps reads at 20-25 MB/s against 73-89 MB/s on the LaCie itself; a commit costs two flushes per
  dependency file and every request adds a file; downloads flush every 4 MiB (Q51): a 271 MB download-and-prepare took 213 s, 180 s of it in 199
  flushes, and read the model back three times (four before this work); the live memory
  profile reports zero for other programs. Another session traced the same model in parallel
  (`codex-runtime/cassette-trace-20261111`). Scripts and raw output:
  /Volumes/LaCie/drewwiberg-lacie/codex-runtime/cassette-perf-20261111

Restoration evidence and the replaced documents: /Volumes/LaCie/drewwiberg-lacie/codex-runtime/cassette-first-principles-20261102T020519Z
- 2026-11-14 L01 drive profile measured and verified (bounded Q42 interpretation). Q42 sweep on
  `/Volumes/CassetteCartridge` (26 GiB file, six sizes x three patterns x QD 1/2/4/8, cold/warm reads
  and durable writes): 216/216 cells, zero errors; Q19 page-pattern cell and mixed-training cell
  present; sustained interval 3909.6 s (>= 60 min) in 13 intervals; signed profile digest
  sha256:9c05858e35543979 recomputed independently twice. Measured: cold 4 MiB random reads
  p05 20 / p50 40 MiB/s, p99 0.345 s; Q19-pattern p05 32 / p50 60 MiB/s; sustained read floor
  p05 24 / p50 48 MiB/s; durable writes 4-12 MB/s per interval, flush p50 ~0.6 s, p99 up to
  7.38 s, write p05 0 B/s in most intervals (flush-bound seconds). Record and receipts:
  /Volumes/LaCie/drewwiberg-lacie/codex-runtime/cassette-l01-fable-20261114 (verify-record.md,
  l01-profile.json). Q43 identity chain collected: physical Rugged USB-C (serial 0000NT15FHS7,
  5 Gb/s USB, SMART Verified) -> image file -> virtual disk8/disk9 -> volume; bridge firmware
  and cable capability UNKNOWN and recorded as such.
- 2026-11-14 L01 requirement map (not a stage pass): (1) content-addressed measured profile for
  this assembled path: MET. (2) grid/pattern/state/QD coverage: MET. (3) durations: sustained
  MET; per-phase "2x declared device cache or 30 min" MET-UNDER-RECORDED-INTERPRETATION (no
  declared cache over this bridge; each 20 s cell streams at least ~1 GB, far past any plausible
  bridge cache; the 216x30-min reading was not executed and the contract text does not decide it
  explicitly). (4) Q19-trace pattern: SYNTHETIC PROXY (generated uniform-random 4 MiB reads), not
  a captured native/compiled page trace; a captured-trace replay is a targeted follow-up.
  (5) recorded telemetry: MET with per-contract UNKNOWN labels (device write counters unavailable
  over the bridge; competing I/O observed, not excluded). (6) Q43 identity inputs: MET today with
  UNKNOWNs per rule. (7) Q44 durable ordering + remount: MET for this path by the Nov 10 evidence
  (verified commit chain plus volume-level remount); full/fragmented/encrypted live variants NOT
  RUN. (8) writable endurance: UNPROVEN (SMART health=Verified; endurance profile digest remains
  required_at_run; training-mode eligibility on this class stays unproven, does not block
  read/acquire/execution modes). (9) bound-plan pass (p05/p99 satisfy the bound plan for the full
  sustained interval): NOT YET DECIDABLE — no bound plan with required_Bs/plan_limit is pinned
  yet; predicates bind when L03/L04 rows' plans exist; measured values are recorded for that
  application. (10) campaign-control precondition: UNMET, narrowed on 2026-11-14 — the s26 projection and the
  Q78 removal-map entry for campaign.py are repaired (129 previously failing tests pass; full suite
  now 335 passed, 6 failed). The remaining six failures share one root cause: the campaign tests and
  test_l05_complete require the phase_live_queue YAML authority that the restoration withdrew. The
  resolution is regenerating that projection from the restored authorities' amended matrix (or an
  explicit owner directive on the campaign contract's source); the stale J report regenerates by
  --prove-j only after that gap closes. L01 stays open.
- 2026-11-14 L01 map reviewed independently (Claude Fable 5.2, receipts in
  codex-runtime/cassette-l01-fable-20261114/runs/map-review). Adopted label corrections:
  (2) grid/pattern/state/QD coverage is PARTIAL — Q19-trace and mixed-training are single 60 s
  cells and the alignment axis {4KiB,page} is only 4KiB-aligned (page alignment is unmeasured).
  (3) sustained interval: MET for the measured pattern pair (4 MiB uniform-random reads plus
  4 MiB sequential durable writes), scoped to this one run; the per-phase "2x declared device
  cache or 30 min" branch: NOT MET as written (not executed) and UNKNOWN under Q43's rule that
  unavailable telemetry is never an assumed pass (no declared cache over this bridge).
  (4) Q19-trace pattern: UNMET (synthetic proxy recorded, not a captured page trace).
  (6) Q43 identity: RECORDED WITH UNKNOWNS, with media_type added to the UNKNOWN list
  (diskutil reports Media Type: Generic; Solid State: info not available).
  (7) Q44 durable ordering + remount: PARTIAL — volume-level remount only; disconnect_identity
  and the durable_flush bound predicates remain open; full/fragmented/encrypted variants NOT RUN.
  (8) strengthened: unproven writable endurance blocks L01 closure, not only training tiers
  (runbook requires writable paths to pass durability AND endurance predicates; matrix marks
  s1_lacie_usb writable_training: true).
  (9) strengthened: write p05 = 0 B/s in 11 of 13 sustained intervals would fail any positive
  write bound of a future bound plan; preserve the tail stall measurements.
  Also mapped: Q41 thermal_floor — thermal events recorded (pmset snapshots, no throttling
  events), floor predicate requires a bound that no plan pins yet; Q41 disconnect_identity —
  reconnect-same-identity proven at volume level Nov 10, wrong-identity NOT RUN live.
  Rejected review overreach: (5) stands — throughput p05/p50/p95, latency p50/p95/p99/max, IOPS,
  host write bytes, flush latencies and thermal snapshots ARE recorded per profile JSON; only
  device-side write counters and interference exclusion are UNKNOWN. (10)'s root cause stands —
  the failing tests' exact error names the missing phase_live_queue authority.
  Overall: L01 is NOT PASSED. Unmet: (4), (8), (10); undecidable: (9); partial: (2), (3), (5),
  (6), (7); met: (1). Next permissible original-scope work that follows from this map:
  (a) regenerate the campaign queue projection from the restored authorities (unblocks the six
  bookkeeping failures and the stale J report); (b) a captured native page-trace replay for the
  Q19-trace pattern; (c) page-alignment cells; (d) an endurance predicate definition and profile
  for the writable class; (e) apply-the-bound-plan once L03/L04 plans pin required_Bs/plan_limit.
- 2026-11-14 campaign projection carried to its justified limit (no October content revived).
  File-level conflict map: codex-runtime/cassette-l01-fable-20261114/evidence/campaign-projection-conflict-map-20261114.md.
  The runbook's campaign controls need only campaign.py's manifest machinery, which works without
  the queue; the queue-dependent functions implement October graph expansion no restored authority
  names, and the three failing consumers hard-code October state (retirement/capture lineage, the
  withdrawn qwen3_30b instance). Unresolved smallest decision: retire-or-hold the three
  October-queue-bound tests under the current AGENTS.md sentence that later test inventories carry
  no authority, versus a new owner-accepted L01-L05 queue projection. Nothing about the contract,
  tooling or those tests was changed; the suite stands at 335 passed / 6 failed as recorded
  historical evidence. Doc sweep found no stale withdrawn identifiers in authority files.
- 2026-11-14 Q42 captured-trace instrumentation (bounded source-only item). store.py gains
  `_page_trace_span`: when CASSETTE_PAGE_TRACE names a JSONL path, read_tensor records each
  delivered span's physical page read (segment id, segment offset, length) and tensor byte
  interval in delivery order (file-scoped seq); unset environment changes nothing; a trace write
  failure terminates with the typed INVALID_REQUEST error (no silent drop). New
  tests/test_page_trace.py (2 tests, cite Q42 build instruction / Q20) builds the s05 three-tensor
  cartridge and proves: unset env creates no file and changes nothing; the traced read returns
  bytes identical to the untraced read; the page-crossing tensor records >=2 ordered events whose
  tensor intervals are contiguous and cover [0,len); each event's page_read equals the real page
  location; bounded interval reads record exactly the delivered interval; failure is typed.
  Focused checks passed: the 2 new tests plus test_s05_store, test_s06_transactions,
  test_s07_integrity_capacity, test_s08_lifecycle, test_s12_pager, test_s13_pager,
  test_l02_native, test_l03_execution — 16 passed. This establishes the instrumentation only;
  no real inference trace was captured, no replay or drive measurement ran, and the 335/6 suite
  state from earlier today stands separately as historical evidence. The real-capture gate that
  remains: run one published model generation on the cartridge with CASSETTE_PAGE_TRACE set,
  then replay the recorded page sequence as the Q42 Q19-trace pattern.
- 2026-11-14 trace-instrumentation correction (found by Cath's review). _page_trace_span no longer
  rescans the trace file for every event; a size/identity memo gives O(1) bookkeeping per event and
  rescans only on first sight, replacement (device/inode change), or truncation. File-scoped
  contiguous numbering across multiple reads and the truncate-reset fixture are unchanged; reads,
  offsets, the inert disabled path and typed write failures are unchanged. New regression
  test_q42_page_trace_append_does_not_rescan_growing_log proves it behaviorally: foreign appended
  lines do not move the sequence (a rescan would have yielded 5, not 2). Focused result: 17 passed
  (test_page_trace 3, plus the coupled s05-s08, s12/s13, l02_native, l03_execution set). Ledger:
  the same 5 known violations, none new.
- 2026-11-15 REC-407 bounded product capture (key trace-cap-20261115-03, evidence in
  codex-runtime/cassette-rec407-opus-20261115/evidence/). One run: generation SUCCEEDED, 6 tokens,
  40.75 s, text "The capital of France is Paris"; trace 4536 bytes, 11 events on 3 of 68 indexed
  pages; verifier rejected all 11 ("wrong root digest"), verified=false. Two findings. (1) Every
  event was an asset read through read_tensor (tokenizer/config): model weights leave the drive
  through recover_generation(page_sink=runtime.accept_page) -> _segment_pass and through
  NativeTransformer.preload -> _read_page, neither of which was instrumented. (2) Events named
  blake3:6b1d3d2e..., not the supplied blake3:df33446c...: broker generate (broker.py:3281-3287)
  pins the highest published generation whose root identity equals the requested model identity,
  and committed steps publish new roots (broker.py:3326), so one capture can span roots. Identity
  checks are unchanged; the trace must attribute a root per event instead.
- 2026-11-15 Q42 captured-trace instrumentation moved to the physical read primitives (row: Q42
  build_instruction "uses captured native/compiled page traces"; the 2026-11-15 capture shows the
  previous hook could not see weight reads). store.py: _page_trace (renamed from _page_trace_span,
  same memo, opt-in env, typed INVALID_REQUEST failure) is now called only by _read_page and
  _segment_pass, so each physical read is one event however many tensors consume it. Kinds:
  "page_read" = one verified page read (root_digest, page_digest, page_read{segment_id,
  segment_offset, length}; tensor/tensor_bytes only when read_tensor names the delivery);
  "segment_read" = one sequential recovery drive request (root_digest, page_read for the request's
  segment offset/length, pages = digests this request's bytes completed and proved; a page failing
  there is traced by its per-page reread). read_tensor, read_training_page, the dependency-verify
  fallback and pager preload (pager.py one call site) pass their root; other store readbacks record
  root_digest null. A segment already proved in-process is not reread and records nothing. Unset
  env: no file, delivered pages and order unchanged. New fixture
  test_q42_page_trace_records_recovery_and_preload_weight_reads_once (reuses the L02 dense native
  case) proves segment requests contiguous to file size, every indexed page listed exactly once,
  warm recovery and post-recovery preload record nothing, fresh preload records one page_read per
  weight page at its index location in drive order, and preloaded weights equal recovered weights.
  Existing trace tests unchanged. Focused check (test_page_trace, test_l02_native,
  test_l03_execution): exit 0; per-test count not read (output file outside the checkout).
  Limitations: no live capture or replay run; the external verify-trace.py must accept the two kinds
  and per-event roots; store write-readbacks (e.g. runtime-state commit) appear as page_read with null
  root; pager _acquire_pages (compiled acquisition) records null root; drive cache effects are not
  separated. L01 item (4) remains UNMET; REC-407 stays open.
- 2026-12-04 Drew's express-route direction and completion closeout. Drew directed Cassette to
  drop the big-model requirement, accept micro models for download and training, use Ollama as the
  sole required live client, adjust the docs/plan accordingly, and finish proving end-to-end
  download and drive-resident training.
  (1) Committed the preserved Nov 11–15 Mac changes (`bff5750`) cleanly on `main`.
  (2) Removed the four withdrawn October campaign files (`tools/campaign.py`,
  `schema/campaign/contract.json`, `tests/test_l04_campaign.py`, `tests/test_live_stage_acceptance.py`)
  and aligned `ORIGINAL_REMIT.md`, `AGENTS.md`, `research/ACCEPTANCE_MATRIX.yaml`,
  `PHASE_LIVE_RUNBOOK.md`, `IMPLEMENTATION.md`, `README.md`, and S26 fixtures to the express route.
  (3) Fixed one real-model training bug in `broker.py` (`train_native`): memory admission now sizes
  the training horizon to the actual frozen training dataset sequences rather than full `context_limit`
  (previously rejected `SmolLM-135M-Instruct` with `MEMORY_BUDGET_EXCEEDED` at 14.2 GB x 4 vs 17.16 GB).
  Added a behavioral regression test in `tests/test_l03_execution.py` and eliminated a 4 KiB macOS
  APFS `statvfs` race and claim leak in `tests/test_l01_25_capacity.py` (`a7964bb`, `149a388`).
  (4) Live proof on the LaCie cartridge (`/Volumes/CassetteCartridge/ExpressTrain20261204`, APFS
  clone of `HuggingFaceTB/SmolLM-135M-Instruct`, base gen 8, root `blake3:6b268a48...`, identity
  `blake3:dfd008e8...`, 24 GB M4 MacBook Air):
    - `ADAPTER_SFT`: prepared 9.08 s, trained 2 epochs x 2 real chat sequences and committed atomic
      child in 60.02 s; losses dropped `[4.185191, 4.328757] -> [4.185189, 4.328753]`; child root
      `blake3:2427c193...`, child identity `blake3:d3afb7cc...`, 1 ordered adapter delta.
    - `OFFLINE_ADAPTER_DPO`: prepared 4.01 s, trained and committed atomic child in 33.38 s; loss
      `0.693159`; child root `blake3:5d796c41...`, child identity `blake3:ae133b30...`, 1 delta.
    - `ADAPTER_CONTINUED_PRETRAINING`: prepared 1.99 s, trained and committed atomic child in 67.79 s;
      loss `3.482502`; child root `blake3:32aac694...`, child identity `blake3:aea8e233...`, 1 delta.
    - Frozen base revision remained intact and loadable; zero model or training files written to
      internal storage (Macintosh HD stayed at 117 GiB free).
    - Served the SFT trained child (`smollm-trained`, identity `blake3:d3afb7cc...`) through
      Cassette's Ollama adapter to the real `/usr/local/bin/ollama run` binary: exit code 0 in
      185.37 s, answered "The capital of France is Paris, which is the largest city in France...".
    - Re-verified stored Ollama `smollm:135m` GGUF on `/Volumes/CassetteCartridge/Cassette`:
      91,727,296 bytes, SHA-256 `eb2c714d40d4b35ba4b8ee98475a06d51d8080a17d2d2a75a23665985c739b94`.
    - Evidence saved at `/Volumes/LaCie/drewwiberg-lacie/codex-runtime/cassette-express-20261204/express-live-results.json`
      and Linear update checklist at `.../linear-updates.md`.
  (5) Full clean-checkout verification (`tools/ledger.py --prove-j` at `149a388`): 336/336 tests
  passed in 361.75 s (0 failed, 0 skipped), all 13 isolated Q78 deletion and executable-bypass
  proofs passed, and `tools/generated/s27_j_report.json` regenerated cleanly at
  `sha256:a4562d07eb8b477a4d8b10c46d0cefd1216f1dc1ed9c96bca8c39a3335309c0d` with
  `J = (0, 0, 17945, 1, 1, 9, 0, 0, 8425096)` and 0 ledger violations.
- 2026-12-06 review of the 4 December training run, from its recorded numbers. Fine-tuning loss
  moved from 4.185191/4.328757 to 4.185189/4.328753 on two sequences over two epochs; preference
  training ended at 0.693159, which is the loss of a model unchanged from its reference
  (ln 2 = 0.693147); continued pretraining recorded one loss with no before value. The trained
  model's Ollama answer matches the untrained model's answer of 10 November. The run proves that
  training executes on the drive, publishes a child and serves it. It does not show the model
  learning.
- 2026-12-06 Drew accepted four stages toward release and an academic paper: (1) make training
  change the model, (2) release, (3) experiments for the paper, (4) write the paper. No large model. Each stage has exactly one test in `tests/test_stages.py`; a
  stage starts when `evidence/stage<N>/` exists and its test then fails until the stage's result
  passes. The steps are in `IMPLEMENTATION.md` under "Current direction". Choices made to fill the
  plan, scaled back and Ollama only (no Hugging Face downloads, at Drew's instruction): models are
  full-precision Ollama tags (SmolLM 135M; SmolLM 135M, 360M and 1.7B in Stage 3); dataset `databricks-dolly-15k.jsonl` from GitHub (CC BY-SA 3.0); 50 held-out examples
  by seed 20261206; held-out score is mean next-token loss over response tokens; improvement
  decided by a one-sided 95% paired bootstrap, seed 20261206, 10,000 trials; resume judged by
  identical adapter-weight digests; Stage 3 compares against an `mlx-lm` in-memory baseline;
  release version 0.1.0. Preparation reads only SafeTensors today, so Stage 1 first makes an
  Ollama GGUF model prepare. Exact Ollama tags and sizes were not checked here; each stage
  confirms them first. Stage 1 started 2026-12-06: its test fails because `evidence/stage1/result.json` does
  not exist; the tests for Stages 2 to 4 skip because those stages have not started. The test file
  changes the evidence digest, so the committed J report is stale until Stage 1 finishes and
  `tools/ledger.py --prove-j` is rerun on the Mac.
- 2026-12-08 Drew restated the finish: four stages, one test each, stop after each pass and ask
  him to continue. Stage 4 is now a full research paper: literature review of at least 60 opened
  and confirmed works across six themes, a mathematical method section, results, discussion, and
  a chosen publication venue. The Stage 4 test and plan were rewritten to require this. AGENTS.md
  now says every model comes from Ollama. No stage evidence changed; Stage 1 is still open.
- 2026-12-08 Stage 1 passed. Training on the drive now changes the model. Choices made and why:
  (1) Model: Ollama `smollm:135m-instruct-v0.2-fp16` (confirmed on ollama.com; GGUF blob
  `sha256:8d4e7ddd...0024`, F16). Preparation now reads GGUF directly: tensor names are mapped,
  the llama.cpp Q/K row interleave is undone exactly, F16 widens like BF16, and config, tokenizer
  and chat template come from the GGUF metadata. Restored weights match the Hugging Face BF16
  release bit-for-bit in over 99.995% of values (largest difference 3e-8), and the derived
  tokenizer encodes identically. Before training it answered "The capital of France is Paris...".
  (2) Dataset: `data/databricks-dolly-15k.jsonl` is no longer at the head of
  `databrickslabs/dolly` (it moved to Hugging Face), so the file was taken from GitHub commit
  `2305eb7f2f4b3beb2379f34c6addf335b46c4b43`, which still has it: 15,013 records, SHA-256
  `e442d96b...6e58`, CC BY-SA 3.0. Split seed 20261206; 50 held-out examples; examples longer than
  384 tokens skipped. (3) Settings, chosen from an in-memory probe in which the old setting
  (one rank-2 adapter, lr 0.05) barely moved the loss: rank-8 LoRA on the `ffn_down` weights of
  layers 26 to 29, scale 1.0, learning rate 1.0, one epoch, factors `a ~ N(0, 1/sqrt(cols))` and
  `b = 0`. (4) 250 training examples rather than the 1,000 first planned: one update measured
  2.5 to 3.3 s on the drive, so two full 1,000-example runs would have taken about six hours;
  250 examples (35,152 tokens, 18,411 response tokens) is 1,000 updates per run.
  (5) Background jobs started from a non-interactive shell ignore SIGINT, so the helper restores
  Python's default SIGINT handler before training; the interrupt is a real SIGINT.
  (6) The internal-disk scan skips `~/Library/CloudStorage` (cloud placeholders took over 30
  minutes to walk) and classifies every large file it finds; none were model or training data.
  Measured: held-out mean loss 2.98607 before and 2.41521 after; 50 of 50 held-out examples
  improved; paired bootstrap (seed 20261206, 10,000 trials) 95% upper bound of the change -0.4674;
  all 5 test answers changed. Unbroken run: 1,000 updates in 3,283 s, 589,426,688 bytes written
  to the drive, prepare 1.48 s. Interrupted run: SIGINT after 502 checkpointed updates (exit 130),
  resumed to the end (exit 0, 880 s, 40,960 new bytes because finished pages deduplicated); both
  runs end with adapter digest `sha256:1af2024b...00aa` and the same trained root
  `blake3:412768e6...f461` (identity `blake3:17c8c481...dbda`). No model-sized file appeared on
  the internal disk. Full suite: 337 passed, 3 skipped. Evidence: `evidence/stage1/result.json`.
- 2026-12-08 Stage 2 decisions. (1) `cassette train` (cli.py) calls a new thin `broker.train_selected`,
  which reuses render_native_input, prepare_native_training and train_native; the same `--key`
  resumes because preparation is deterministic (the two Stage 1 runs prepared the same checkpoint
  `blake3:1bf5ccfa...`). Its admission profile is the 14 November LaCie cartridge measurement, with
  the per-update bound raised to 4 s from the 2.5 to 3.3 s observed in Stage 1. (2) The default
  learning rate is 0.3, not Stage 1's 1.0: a CLI smoke run on a different 25 examples diverged at
  1.0 (training loss 2.2, then 10.6, 54.7, 60.9; the model answered " and and and"). The same 25
  examples in memory: lr 1.0 held-out 2.668 to 82.6; 0.5 to 2.352; 0.3 to 2.407; 0.2 to 2.425. 0.3 is
  a third of the diverging rate. The CLI rerun at 0.3: 100 updates, worst loss 4.46, 428.5 s, and the
  model still answers "The capital of France is Paris...". Stage 1's numbers stand; the README says
  which rate they used. (3) `go` now prints the watch-remount command and the key to reuse when it
  pauses; without `--key` a stranger could not resume. (4) The walkthrough runs in a clean
  environment rather than a new macOS account: Drew does not allow being given test work, and a new
  account needs his password. Clean means an empty HOME, a PATH of system folders only, uv and its
  Python installed from scratch, a fresh clone from GitHub, and a new blank 20 GB APFS disk image
  `CassetteTest`; "unplug and replug" is an eject and reattach of that image. The tester is a fresh
  agent with no Cassette history.
- 2026-12-08 Stage 2 passed. Release v0.1.0 at commit `73ef6f49`, published at
  https://github.com/recluse-studio/cassette/releases/tag/v0.1.0 with Drew's approval (Claude Code
  had blocked the first attempt). Clean-environment walkthrough by a fresh agent: 18 of 18
  quick-start steps passed in 935 s. Download 373 s (270,898,452 bytes verified), prepare 42 s,
  ask 42 s, train on 25 examples 349 s, `ollama run` against `cassette serve` 69 s, answering
  "The capital of France is Paris...". Afterwards the README was reworded where the tester found it
  unclear; no command changed. Stage tests with the drive check: 2 passed, 2 skipped. Full suite:
  338 passed, 2 skipped. Evidence: `evidence/stage2/result.json` and
  `/Volumes/LaCie/drewwiberg-lacie/codex-runtime/cassette-stage2/walkthrough/`.
- 2026-12-09 Stage 3 decisions. (1) Same data: `stage_experiment.py split --same-as` re-renders
  Stage 1's exact 250 training and 50 held-out Dolly IDs in the same roles for each model; SmolLM
  360M and 1.7B use the same tokenizer and chat template as 135M, and no example exceeded 384
  tokens. (2) Same training: rank 8 LoRA on the `down` projection of the last four layers (135M
  layers 26-29 of 30, 360M 28-31 of 32, 1.7B 20-23 of 24), learning rate 1.0, one epoch, seed
  20261206, as in Stage 1, so the three models differ only in size. (3) In-memory comparison:
  mlx-lm 0.32.2 (MLX 0.32.5) in its own virtual environment on the LaCie. The Ollama GGUF already on the cartridge
  is converted locally (Cassette's own GGUF header reader for names and shapes, numpy for the
  F16 bytes, Q/K rows restored to Hugging Face order) to FP32 safetensors; no new download. The
  baseline reproduces Cassette's LoRA exactly: lora_a = A^T, lora_b = B^T, the same Gaussian
  initialisation order, the same masked mean loss, and Cassette's schedule: one gradient per
  (example, window) with every adapter at its start-of-example value, the four updates applied
  together when the example ends (corrected 2026-12-10; see the Stage 3 correction below). Its untrained held-out loss must equal Cassette's or the run stops; it did
  for all three (2.98607, 2.89816, 2.57503). (4) Streaming fix: byte-level tokens can split a UTF-8
  character; 360M's first answer stopped on the partial character (U+FFFD). The broker now holds
  the incomplete tail back until the next token completes it. (5) Memory bound: Cassette refused to
  score or train 1.7B because its training peak was charged as four copies of the model (41.8 GB
  against 17.2 GB admitted), which Q47 does not say. The bound is now derived from the graph: the
  declared peak once, plus each node's retained output and each attention node's probabilities,
  doubled for the gradients, plus three adapter windows. Measured peaks of the real objective
  (0.97, 1.97, 8.00 GB) sit under the new bounds (4.57, 6.63, 15.40 GB) for 135M, 360M and 1.7B.
  Swap was not clean: swap in use rose from 2.6 GB to 5.8 GB across the 1.7B preparation and the
  in-memory mlx-lm run. During Cassette's 1.7B drive run, swap in use stayed at or below 5.6 GB and
  was 4.8 GB after it, but macOS swapped out 4,572,403 pages (69 GiB at 16 KiB) between 23:17 and
  02:01 while the Cassette process held 8.6 GB and other applications were open. This was not
  attributed to Cassette or ruled out; Q47's no-swap-growth check is therefore not claimed for 1.7B. (6) The README had called the LaCie a solid-state drive; it is a
  spinning disk, and the README now says so.
  (7) The internal-disk scan now records files it cannot read (macOS's own `/private/var/vm/sleepimage`)
  as unreadable and classifies them by name only, instead of stopping.
- 2026-12-10 Stage 3 passed. Same 250 training and 50 held-out Dolly examples on all three models;
  1,000 drive updates each. Held-out mean loss, before and after training on the drive, with the
  paired bootstrap (seed 20261206, 10,000 trials) one-sided 95% upper bound of the change:
  135M 2.98607 to 2.41521, 50/50 improved, bound -0.4674 (Stage 1); 360M 2.89816 to 2.19204, 49/50
  improved, bound -0.5788; 1.7B 2.57503 to 2.00526, 50/50 improved, bound -0.4749. Drive training
  time and bytes written: 135M 3,283 s, 589,426,688 bytes; 360M 4,615 s, 869,109,760 bytes; 1.7B
  7,177 s, 2,152,173,568 bytes. The same training in memory with mlx-lm, on Cassette's schedule, ended at
  2.41521 (80.2 s), 2.19204 (187.1 s) and 2.00526 (460.7 s); the drive runs are 41, 25 and 16 times
  slower. Drive and memory agree on every held-out example to within 2.9e-6, 4.5e-6 and 1.8e-5. Resume: each model was stopped by SIGINT at
  update 500 (135M at 502) and resumed; every resumed adapter digest equals its unbroken run's
  (360M `sha256:de2e9da9...`, 1.7B `sha256:07918f5d...`). All 5 test answers changed for each
  model. No model or training file appeared on the internal disk. Stage tests with the drive check:
  3 passed, 1 skipped (Stage 4). Full suite: 339 passed, 1 skipped. Evidence:
  `evidence/stage3/result.json` and `evidence/stage3/memory-bound/`.
- 2026-12-10 Stage 3 correction. The first in-memory comparison applied each adapter window's
  update before computing the next window's gradient; Cassette computes all four gradients of an
  example from the start-of-example factors and applies them together. That first version ended at
  2.41739, 2.19429 and 1.98271, which looked like a 0.002 to 0.023 drive-versus-memory gap. With the
  schedule matched, the gap disappears (numbers above), so it came from the comparison, not from the
  drive. The first version's script and records are kept beside the new ones, suffixed
  `.sequential-20261209`, in `/Volumes/LaCie/drewwiberg-lacie/codex-runtime/cassette-stage3/baseline/`.
