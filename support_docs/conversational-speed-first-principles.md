# Conversational speed from first principles — exploration record

Status: exploration, not a build contract. Nothing here changes AGENTS.md, IMPLEMENTATION.md,
FIRST_PRINCIPLES.md or MATHS.md.

This file records an open question about Cassette and the answers given to it, in order.
Later entries are appended below; earlier entries are not rewritten.

| Entry | Date | What it is |
|---|---|---|
| 1 | 2026-11-11 | The initial prompt, verbatim |
| 2 | 2026-11-11 | Initial assessment (Claude Fable 5.2), unreviewed |
| 3 | 2026-11-11 | What the repo's existing maths covers, and how it bears on the question |
| 4 | 2026-11-11 | Theory applied to the code on the actual hardware: laws, changes, measurements, open decisions |

---

## Entry 1 — the initial prompt (2026-11-11, verbatim)

```text
I want to think through one question from first principles, using mathematics and physics only.

THE QUESTION
Could a very large language model, far too big to fit in a computer's working memory, ever respond at conversational speed (about ten words a second) when most of it lives on separate storage and only what is needed is brought to the processor? I want to know what is fundamentally possible, not what today's products can do.

GROUND RULES
- Reason from mathematics and physics. Do not ground answers in current product specifications (drive speeds, cable standards, chip models). You may mention today's technology only as a single reference point, clearly labelled, to show how far reality is from a limit.
- Separate three kinds of statement and label each one: PROVEN (a theorem or physical law, with its name), DERIVED (follows from stated assumptions; state them), and OPEN (unknown or only believed).
- Do not assume an answer. If a claim has a counterexample or lacks a proof, say so.
- Write in plain language. Explain every term the first time it appears. Short sections, no jargon for its own sake.

STARTING POSITION (challenge it, do not accept it)
A previous discussion reached these four claims. Test each one hard.
1. Work per word. To produce a word exactly, the model's current state must be combined with every weight taking part in that word. Call that count A. For arbitrary weights none can be skipped. The only mathematical levers are a model designed so A is small, or giving up exactness for fewer bits at the cost of error.
2. Energy. The minimum energy to do the arithmetic (Landauer's limit) is many orders of magnitude below a laptop's power budget, so energy is not the barrier.
3. Movement. The real barrier is that weights are stored in one place and arithmetic happens in another, joined by a narrow channel. Channel capacity (Shannon) is not fundamentally limiting at this scale; stored bits can be read in parallel; and the weights need not move at all if arithmetic happens where they are stored, because the state is tiny and the weights are huge.
4. Spinning disks. A single moving read point is capped by material strength and magnetic stability, which leaves it short of conversational speed for a large model.

WHAT I WANT WORKED OUT
A. Is claim 1 actually true? For a matrix of trained weights and an unknown input, what is the provable minimum amount of stored information that must be consulted to get the exact product? What changes if unlimited preparation is allowed beforehand? What is known (cell-probe and communication-complexity results), and what is only conjectured?
B. If exactness is relaxed, what does rate-distortion theory say about the trade between bits consulted per word and error in the output? What would have to be measured on a real model to know where it sits?
C. For models that choose a few specialist sections per word: what is the minimum expected amount that must be fetched per word, given a fixed amount of memory to keep popular sections in? Express it in terms of how unevenly the sections are used.
D. What are the true physical limits on reading stored bits and on carrying them to a processor: energy per bit, parallelism, signal speed, heat removal? Which of these would bind first at a trillion multiply-and-adds per second?
E. Compare the two arrangements on fundamentals: moving weights to the arithmetic versus doing arithmetic where the weights are. What must travel in each case, and what does each cost in energy and time?
F. Give the conclusion as a short list: what is impossible by law, what is possible in principle, and which single quantity most decides the outcome.

DELIVERABLE
A written answer of about two pages, in the order A to F, each claim labelled PROVEN, DERIVED or OPEN, ending with the three or four measurements on a real model and a real machine that would turn the DERIVED and OPEN items into facts.

CONTEXT (background only)
This comes from Cassette, an open-source project that keeps a full model on an external drive and runs it from a consumer Mac. Today it runs a model larger than the Mac's memory correctly but slowly, by swapping pieces in and out from the drive. The question is whether that slowness is a law of nature or an engineering arrangement.
```

---

## Entry 2 — initial assessment (2026-11-11, Claude Fable 5.2)

Provenance: written in one pass from memory of the literature, with no sources fetched and no
measurements taken. The named theorems and the order-of-magnitude figures have not been checked
against the original papers. Treat every citation as a pointer to verify, not as a verified fact.

### Can an out-of-memory model talk at conversational speed?

**Short answer:** no law of nature forbids it. Claim 1 is false as stated, claims 2 and 3 hold,
and claim 4 holds only for a single read point. The slowness is an arrangement, not a law.

Working figures: 10 words a second on a model with 10¹¹ weights is 10¹² multiply-and-adds a
second. A trillion-weight model needs ten times that.

### A. Must every weight be consulted?

Take a table of weights with n rows and n columns (n² weights) and an input list of n numbers.

- **PROVEN (sensitivity argument).** With no preparation, every weight that meets a non-zero
  input must be read, because changing it changes the answer. Weights meeting a zero input can be
  skipped, so the true count is rows needed × non-zero inputs, not n².
- **PROVEN (trivial counterexample to claim 1).** With unlimited preparation and unlimited
  storage, you can store every possible answer in advance and read only the answer: n numbers. So
  "none can be skipped" is not a law. The law is a trade between extra storage and reads.
- **PROVEN (Chakraborty–Kamma–Larsen, 2018).** This is a cell-probe result: it counts only
  storage cells read and treats arithmetic as free. For tables of single bits, if you keep the
  table plus r extra prepared bits, then reads per input × r is at least about n³. With little
  extra storage you read essentially everything; the best possible is about n^1.5 reads with
  n^1.5 extra bits, and that is achievable.
- **OPEN.** With much more extra storage (still a sensible amount), no lower bound much above n
  is proven. The "OMv conjecture" (Henzinger et al., 2015) says total time cannot fall
  meaningfully below n² per input; it is believed, not proven. The tight results are for bits;
  their extension to trained real-valued weights is believed, not proven.
- **PROVEN (communication complexity: bits two parties must exchange).** If the weight-holder
  must send, it sends essentially the whole table. If the input-holder sends, n numbers suffice.
  This is the mathematical root of claim 3.

Verdict: claim 1 misses three levers: zeros in the state, prepared redundancy, and any exact
structure in the trained weights (whether such structure exists is OPEN).

### B. Giving up exactness

Rate-distortion theory gives the fewest bits needed to describe something to a set accuracy.

- **PROVEN (Shannon, 1959).** For bell-curve-distributed numbers, each extra bit per number cuts
  squared error by four. No scheme does better.
- **DERIVED** (assumes small errors, so output damage is roughly quadratic in weight error). What
  matters is error in the output, not in the weights. Weight directions the output is insensitive
  to deserve zero bits ("reverse water-filling"). Total bits needed is the sum, over sensitive
  directions, of half the log of (sensitivity × spread ÷ tolerated error).
- **DERIVED.** Stored bits and consulted bits differ. For one given input, the answer contains
  only n numbers of information; the gap between that and what must be read is the open territory
  of section A.

To place a real model, measure its sensitivity spectrum and the curve of output error against
bits per weight. Reference point only: today about 4 bits per weight costs little.

### C. Models that pick a few specialist sections

Suppose there are N sections of size s, k are used per word, and memory holds m. Let pᵢ be the
chance section i is needed for a word.

- **PROVEN (Aho–Denning–Ullman, 1971; assumes each word's choices are independent).** The best
  policy keeps the most popular sections. Minimum expected fetch per word is
  s × (k − the summed popularity of the kept m). Only the tail of the popularity curve is paid
  for.
- **DERIVED.** If usage is even, the missed fraction is 1 − m/N, so memory helps only in
  proportion to its size. If usage is steep, a small memory captures most of it.
- **PROVEN (Belady, 1966).** With perfect foresight the best policy evicts what is needed
  furthest ahead; real text is topical, so the truth lies between this and the independent case.
- **Caveat (DERIVED).** Such models are usually trained to use sections evenly, which is the
  worst case. Each layer's choice also depends on the previous layer, so fetches form a chain
  unless predicted.

### D. Physical limits

- **Arithmetic energy, PROVEN (Landauer).** Erasing a bit costs about 3×10⁻²¹ joules at room
  temperature. At roughly a thousand erasures per multiply-add, 10¹² a second costs microwatts.
  Claim 2 holds. Reference: today's chips spend around a picojoule each, about a watt.
- **Transport energy, PROVEN (Shannon).** The minimum is the same 3×10⁻²¹ joules per bit. Moving
  10¹³ bits a second costs tens of nanowatts. Reference: today's links spend about a billion
  times more.
- **Capacity and parallelism, PROVEN/DERIVED.** Channel capacity grows with bandwidth and with
  the number of parallel paths; stored bits are separate objects readable simultaneously. Nothing
  binds.
- **Signal speed, PROVEN (relativity).** About a nanosecond per 30 cm. Even 100 chained round
  trips per word is negligible against 100 milliseconds.
- **Heat.** At the limits it is microwatts, so it is not a law-level barrier.
- **Single moving read point, DERIVED.** This rests on two laws: rim speed cannot exceed
  √(strength ÷ density), roughly 1 km/s for the best materials; and a magnetic bit needs about 50
  times the thermal energy to stay stable, giving roughly 3 nanometres per bit. Speed ÷ spacing
  is about 3×10¹¹ bits a second. The need is 10¹²–10¹³, so it falls short by 10–30 times even at
  the limit. Reference: today's disks are about 100 times below that limit. Claim 4 holds, but
  only for one read point.

**What binds first:** none of the laws. The only fundamental shortfall is the single serial read
point.

### E. Two arrangements

- **Move weights to the arithmetic (DERIVED).** Per word, bits per weight × weights used and not
  already in memory must cross: about 10¹² bits per word here.
- **Do arithmetic at the weights (DERIVED).** Only the state crosses: width × layers × two
  directions, about 10⁷–10⁸ bits per word. The saving is roughly the model's width, a factor of
  10⁴ or more, matching the communication result in A.
- **Same in both.** The arithmetic count is unchanged.
- **Challenge to claim 3.** "The state is tiny" is true per word, but the conversation memory
  (stored past states) grows with length and can approach the weights' size; it must live beside
  the arithmetic.
- **Cost of in-place.** Storage must be able to compute. That costs matter and design, not energy
  or time.

### F. Conclusion

**Impossible by law**
- Exact answers for arbitrary weights, with a dense state and little prepared redundancy, while
  reading much less than everything.
- Sending fewer than the state's worth of numbers.
- Beating the rate-distortion curve, or the popularity tail, on fetch volume.
- One moving read point feeding a large dense model at conversational speed.

**Possible in principle**
- Conversational speed at any model size: energy, capacity, signal speed and heat all leave many
  orders of magnitude spare.

**The deciding quantity**
- Bits that must cross the storage-to-arithmetic boundary per word, set against the bits per
  second that boundary carries.

For Cassette: a passive drive does no arithmetic, so it sits in the first arrangement, and its
speed is that ratio.

### Measurements that turn this into fact

1. **Weights touched per word** on the real model: count zeros in the state and sections chosen,
   layer by layer.
2. **Output error against bits per weight**, plus the sensitivity spectrum, to place the model on
   the rate-distortion curve.
3. **A usage trace of sections**: the popularity curve and how soon sections are reused, which
   gives the miss fraction for any memory size.
4. **On the machine**: sustained bits per second across the boundary under the real access
   pattern, and the delay per fetch. Dividing measurement 1 × bits per weight × miss fraction by
   this rate gives words per second.

### Known weak points in this entry

- Citations and the exact form of each bound (especially the cell-probe trade-off and the
  independent-reference caching result) are recalled, not checked.
- The single-read-point figure uses round numbers for material strength and magnetic stability;
  it is good to an order of magnitude at best.
- Section A treats one matrix product. A whole model is a chain of them with non-linear steps
  between, and no result quoted here covers the chain as a whole.

---

## Entry 3 — the repo's existing maths against this question (2026-11-11, Claude Fable 5.2)

Drew's question: what do the maths already in the repo represent and work towards, and are they
relevant, tangential or irrelevant to the question in Entry 1?

Read in full: `MATHS.md`, `FIRST_PRINCIPLES.md`, and E-009 to E-012 in `research/EVIDENCE.md`.
Read in part: Q37, Q47 and Q68 in `research/RESEARCH.md`, and the README, handoff and results
files of `pure_math_lab` and `pure_math_astra`. The individual proof notes in those two folders
were not read.

### What the existing maths works towards

One aim: answer each word while touching only a fraction of the model's bytes, with a proved
bound on the error that causes. In the terms of Entry 2, the repo's maths tries to shrink the
amount that must cross per word. It does not try to widen the crossing, and it takes the
arrangement (passive drive, arithmetic in the Mac) as given.

### Piece by piece

| Existing maths | What it says, in plain terms | Bearing on the question |
|---|---|---|
| E-009 and Q37: service bound | Time per word is at least the largest of: drive bytes missed ÷ drive rate, memory bytes moved ÷ memory rate, operations ÷ compute rate. | **Relevant, directly.** This is the deciding quantity of Entry 2 section F, already written down in August, and more complete. |
| E-011: the bound applied to Kimi K3 | That model touches about 139 GB per word. Even with every byte in memory, a machine moving 819 GB a second manages under 6 words a second. | **Relevant, and it corrects Entry 2.** See below. |
| MATHS.md §5: description plus fresh sampling (Theorem 5, Proposition 5.3, Theorem 5.4) | Keep a compact stand-in for a weight table in memory; per word, fetch a few randomly chosen columns of what the stand-in gets wrong. Error falls as 1 ÷ (columns fetched). At the far end, storing every answer in advance needs almost no fetching but absurd storage. | **Relevant.** This is the "give up exactness" trade of Entry 2 section B, stated as proved upper bounds with honest limits. |
| MATHS.md §9: rejected claims | Rejects "every weight must be read whatever the storage" and "fast execution if and only if compressible". | **Relevant.** The repo rejected claim 1 of the prompt in August, for the same reason Entry 2 section A did. |
| MATHS.md §6: error across layers (Lemma 6) | Given an error allowance for the whole model, how to share it across layers at least cost. Holds only under stated independence assumptions; no general rule for chains. | **Relevant, conditionally.** It addresses the weak point Entry 2 admitted: a model is a chain of products, not one. |
| MATHS.md §8: resource certificate | A plan must state its fresh drive traffic per step and in total, and how that converts to page reads and latency. | **Relevant as bookkeeping.** It is where the deciding quantity gets recorded for a real plan. |
| MATHS.md §1–§3: compatibility, atom count, universality | Which kinds of workload one stand-in can serve within tolerance, how many stand-ins are needed, and a proof that pairwise checks cannot settle it. | **Tangential.** It governs whether an approximation is trustworthy across workloads, not how fast anything runs. It gives no number for bytes per word. |
| MATHS.md §4: whitening | A common shortcut (rescale, then keep the largest components) is exact only in a special case. | **Tangential.** A caution about technique. |
| MATHS.md §7: observation adequacy | The chooser of a stand-in only sees the prompt, not the true task; doing well on seen prompts proves nothing off them. | **Tangential.** It touches Entry 2 section C (you cannot pre-fetch what you cannot predict) but gives no fetch bound. |
| `pure_math_lab`: sharper sampling rule | A better way to choose which columns to fetch, improving the constant in Theorem 5 by a factor that grows with how uneven the columns are. | **Tangential.** It sharpens one lever; the 1 ÷ (columns) law stays. |
| `pure_math_astra` (paused): fixed versus query-chosen sampling, small explicit samplers, lower bounds in restricted models | Further refinements of the same sampling lever. | **Tangential.** Same reason. |

Nothing read is irrelevant. But the weight of the existing maths (sections 1 to 4 and 7 of
MATHS.md, and both research folders) sits on trustworthiness of approximation and on refining the
sampling lever, not on the question of whether conversational speed is possible.

### Two corrections to Entry 2 that the repo's maths supplies

1. **There are two crossings, not one.** Entry 2 treated the drive-to-processor path as the only
   boundary. E-009 names a second: memory to the arithmetic. E-011 shows that for a model touching
   139 GB per word, that second crossing alone fails ten words a second on the fastest machine the
   August matrix named. So for such a model on a general-purpose computer, exact execution is too
   slow even with a perfect drive. DERIVED, from the repo's recorded byte count and a labelled
   product figure. The conclusion "no law forbids it" stands, but the practical conclusion
   sharpens: on a machine of this kind, the only route is to touch fewer bytes per word.
2. **Shannon's rate-distortion result was misapplied.** Entry 2 section B quoted the result for
   randomly drawn numbers. A trained weight table is one fixed object, not a random draw.
   MATHS.md §5 says this explicitly and defines a separate curve for one fixed table, for which
   no matching lower bound is known. Section B's "no scheme does better" should be read as OPEN
   for a fixed trained table.

### One caution about the repo's main speed lever (DERIVED, new here, unchecked)

Theorem 5 measures error against the size of the whole weight table times the size of the input.
The useful yardstick is error against the size of the actual answer. For an input with no special
alignment to the table, the answer is smaller than Theorem 5's yardstick by a factor of the square
root of the number of columns. Converting, the columns that must be fetched come to roughly

    (number of columns) × (fraction of the table the stand-in misses) ÷ (tolerated error squared).

That is fewer than all the columns only if the stand-in already misses less than the tolerated
error squared, in which case sampling has little left to do. Halving the error by sampling costs
four times the reads, whereas one more stored bit per weight quarters the squared error. On this
reckoning the stand-in does nearly all the work and sampling does little. Real inputs are not
unaligned, so this needs measuring: the fraction of each table a stand-in misses, and how actual
activations line up with the table's strongest directions.

### What the existing maths does not cover

- A bound on bytes fetched per word for models that pick specialist sections, in terms of how
  unevenly sections are used (Entry 2 section C). Q47 gives an eviction order, not a bound. The
  paging added on 2026-11-11 is this arrangement, running without a prediction of its fetch rate.
- Zeros in the state as a way to skip weights (Entry 2 section A).
- Bits per weight as an explicit lever. MATHS.md leaves "description class" abstract.
- Physical limits and the arithmetic-at-the-weights arrangement (Entry 2 sections D and E). These
  are outside the product as specified.
- Proven lower bounds. The repo rejects a false one and cites no true one.

Also recorded in `FIRST_PRINCIPLES.md` (2026-11-10, finding a): the compiled path as implemented
does not yet reduce bytes read per word on a real model. The maths is aimed at the right quantity;
the implemented mechanism does not yet realise it.

### Where this leaves the exploration

The repo already holds the right deciding quantity and a proved, modest lever for reducing it.
What it lacks, for this question, is a measured or bounded value of bytes touched per word on a
real model under each lever: exact paging with a cache, fewer bits per weight, and stand-in plus
sampling. Those three numbers, set against the drive rate and the memory rate, answer the
question for a given machine.

---

## Entry 4 — theory applied to the code on this hardware (2026-11-11, Claude Fable 5.2)

Drew's instruction: improve Cassette's performance from pure physics and mathematics, apply as much as
possible to the code, and keep to the actual hardware (external spinning disk, an Air-class laptop,
direct downloads). Every change below is exact: no weight is approximated, skipped or left out.

Hardware as measured today: MacBook Air, 24 GB; LaCie 5 TB spinning disk on USB; the cartridge is an APFS
volume inside an image file on that disk. Measurement scripts and raw output:
`/Volumes/LaCie/drewwiberg-lacie/codex-runtime/cassette-perf-20261111`.

### 1. The laws used

A request costs load time, plus time per word, plus closing time. Each has a floor.

| # | Statement | Status |
|---|---|---|
| L1 | **Every byte must cross once.** To use a model and to prove its bytes (the store's rule), each stored byte must leave the drive at least once per process. Load traffic is at least S, the model's size as stored. | PROVEN (counting argument) |
| L2 | **Per-word misses.** A dense model touches every weight on every word, in the same order. With a cache of C bytes, at least S − C bytes must be re-read per word, and evicting the weight needed furthest ahead achieves exactly that. | PROVEN (Belady 1966, for a known access order) |
| L3 | **Cache at stored width.** A cache that holds a weight in a wider form than it is stored wastes the difference. Holding 16-bit weights as 32-bit numbers makes the cache cover half as many weights, so misses are S − C/2 instead of S − C. Widening 16-bit to 32-bit at the moment of use is exact. | PROVEN (lossless representation) |
| L4 | **Routed experts.** For sections chosen per word with fixed probabilities, the best cache keeps the most popular. A rule that evicts by expected time to next use reduces to L2 for weights used every word and to keep-the-popular for routed ones. | PROVEN in both limits (Belady; Aho–Denning–Ullman 1971); DERIVED in between |
| L5 | **A spinning disk charges a fixed delay per request.** Time per read is t₀ + bytes ÷ R. Requests far smaller than t₀ × R waste most of their time. | DERIVED from seek and rotation mechanics; t₀ and R MEASURED below |
| L6 | **A pure function of proven bytes need not be recomputed.** If a file's bytes hash to the same digest, any check that depends only on those bytes gives the same answer. | PROVEN (determinism; collision resistance assumed, as everywhere in the store) |
| L7 | **Closing time is flush count × flush delay.** On this drive a durable flush costs a fixed delay whatever the byte count (0.2 s directly, 1.4 s inside the image when quiet, several seconds when busy), so the number of flushes is the cost. | MEASURED |
| L8 | **Checkpoint spacing.** With a checkpoint costing c seconds and an interruption every M seconds on average, the spacing that loses least time is √(2cM). | PROVEN to first order (Young 1974) |

### 2. Drive measurements (MEASURED, 2026-11-11)

| Read of fresh data | Rate |
|---|---|
| LaCie directly, 64 KiB requests, no system cache | 4 MB/s |
| LaCie directly, 4 MiB requests, no system cache | 39–54 MB/s |
| LaCie directly, 32–64 MiB requests, no system cache | 88–89 MB/s |
| LaCie directly, ordinary buffered reads | 73–81 MB/s |
| Inside the cartridge image, any request size, buffered or not | 20–25 MB/s |
| Inside the image, one region shared between 2, 4 or 8 interleaved readers | 20–25 MB/s, no gain |

| Durable flush of one 4 KiB write, eight samples, quiet drive | Median | Range |
|---|---|---|
| Directly on the LaCie | 0.20 s | 0.15–0.29 s |
| Inside the cartridge image | 1.44 s | 0.81–2.28 s |

Fitting L5 to the direct figures gives R ≈ 107 MB/s and t₀ ≈ 16–68 ms. The image layer removes the
benefit of large requests and caps reads at about a quarter of what the same disk delivers directly.
The hypothesis that several readers could hide the image's per-request delay was tested and is false:
the image serves requests one at a time. Flushes are seven times slower inside the image. (Yesterday,
with a download running, a flush took 3.8 s median directly and 10.8 s inside the image.)

### 3. What was wrong, by law, and what changed

| Law | Finding in the code | Change | File |
|---|---|---|---|
| L3 | 16-bit weights were cached as 32-bit, so a model that would fit was paged from the drive on every word. | When the 32-bit model does not fit, the cache holds each weight at its stored width and widens it at use. | `pager.py` (`_weight`) |
| L1 | One request read the model's bytes several times: a whole-file hash, then every page again, then the load, which also re-read each shared 4 MiB page once per small tensor. For the 4B model, computed from its layout: about 26 GB for an 8.0 GB model. For the 135M model: 1,990 MB for 269 MB. | The whole-file hash and the page proofs now come from one sequential read in 32 MiB requests (also L5). The pages proved in that read are handed straight to the runtime, which builds its weights from them. What a warm process still lacks is read in drive order, each page once. | `store.py` (`_segment_pass`, `recover_generation`), `pager.py` (`accept_page`, `preload`), `broker.py` |
| L6 | Every tensor read re-validated the whole model manifest: 97% of read CPU time. | Root and index bytes are still read and hashed on every call; the structural proof of a given pair of digests runs once per process. | `store.py` (`load_root`) |
| L6 | The tokenizer was read from the drive, verified and rebuilt twice for every word. | Once per operation. | `compiler.py` (`native_decoder`), `broker.py` |
| L4 | Eviction treated routed experts like dense weights, so it dropped the experts just used, popular or not. | Eviction by expected next use: distance in the fixed order, plus one full pass for each pass the weight has been skipping. Unchanged for dense weights. | `pager.py` (`_evict`) |
| L1 | A serving process reloaded the whole model for every request, and for every word when a hold forced per-word commits. | A new runtime takes over the weights the last one proved, when their page identity is the same. | `pager.py` (`inherit`), `broker.py` |
| (memory law, Q47) | Admission charged one layer's chosen experts for a single position, but a prompt of many positions routes to more experts inside one layer, and the layer in use cannot be evicted. | Admission charges the chosen experts for every position of the admitted horizon, capped at the layer's full set. Found by reading the code, not by a failing run. | `pager.py` (`_admit`) |

The certificate arithmetic, the commit protocol, the durable-write order and every error path are
unchanged. Tests: the L02 native test now uses a 16-bit model for one of its cases and asserts
source-width caching, the one-pass load (every page handed over exactly once, no second read),
exact agreement with the whole-model result under the smallest admissible cache for dense and routed
models, and weight reuse across requests. 148 tests across store, transactions, integrity, lifecycle,
pager, native model, execution, broker, failure rows, interoperability and invalidation pass.

### 4. Results (MEASURED)

All runs are on the Air and the LaCie, cartridge inside the image, other programs open. Another session
was tracing the same model on the same drive during part of this work; runs that overlapped it are
marked and not used for timing. "Before" figures marked (record) are this morning's recorded run
(`FIRST_PRINCIPLES.md`, 2026-11-11); the rest were taken today on the unchanged code.

**Qwen3-4B (8.04 GB stored as 16-bit, 16.09 GB as 32-bit), one question, 64 words, through the broker**

| | Before | After |
|---|---|---|
| Seconds for the request | 5,958 (record) | 360 |
| Seconds to the first word | not recorded | 247 |
| Seconds per word after the first | 93 (record) | 0.72 |
| Drive traffic | 159 GB moved (record) | one 8.2 GB pass, then none per word |
| Output text | 286 characters | identical, character for character |

Where the 360 s went (clean run, 14:14–14:20, nothing else on the drive): 239 s reading and proving the
model once (34 MB/s through the image), 48 s computing 64 words, 67 s closing (53 flushes). Two earlier
runs of the same request agree: 426 s on the first version of the changes (0.64 s per word), and 514 s
while the other session's trace was running on the same drive. The morning's 5,958 s excluded a
separate verification pass that ran before its clock started; the 360 s includes everything.

**Qwen3-4B with the cache deliberately cut to 4.83 GB (pager alone, 3 words, 14:32–14:40)**

| | Measured | Law |
|---|---|---|
| Bytes re-read per word | 3,230 MB in 176 reads, every word | S − C = 8.04 − 4.83 = 3.21 GB (L2) |
| First re-read word | 142 s (24 MB/s from the drive) | (S − C) ÷ rate |
| Second and third words | 12.8 s and 6.5 s | the system's own file cache served the same bytes again |

The re-read amount sits on the floor L2 predicts. The later words were fast only because the Mac had
spare memory to keep those file bytes; that is outside Cassette's admitted memory and cannot be
relied on for a model that fills the machine.

**Qwen3-4B held entirely as 32-bit (12 words, 14:20–14:32)**

| | Stored-width cache (64-word run above) | Whole model as 32-bit |
|---|---|---|
| Memory held for weights | 8.0 GB | 16.1 GB |
| Seconds to load | 239 | 468 |
| Seconds per word, settled | 0.72 | 0.30 |
| Seconds per word, first eight words | 0.7 | 56, 8.5, then 3–4 each |
| Seconds to close | 67 | 142 |

Held as 32-bit the arithmetic is about twice as fast per word once settled, because nothing is widened.
But 16 GB of weights on this 24 GB Air, with other programs open, slowed the load, the first words and
the close. For a short answer the stored-width cache was faster end to end. A middle course was tried
(keep some weights pre-widened when room allows): it measured 0.72 s per word against 0.64 s without
it, no gain, and was removed.

**SmolLM-135M (269 MB stored as 16-bit), pager alone, same memory allowance before and after**

| Cache allowance | | Before | After |
|---|---|---|---|
| 269 MB | drive reads per word | 171 reads, 134.5 MB | none |
| 269 MB | seconds per word | 5.0 | 0.12 |
| 242 MB | drive reads per word | not run | 28.3 MB (the floor S − C is 27 MB) |

The final numbers out of the model were bit-identical in every case (same SHA-256 of the output vector as
the whole-model run).

**Download and prepare, SmolLM-135M (271 MB), fresh scratch cartridge, 14:52–14:56**

| | Measured |
|---|---|
| Total | 213 s |
| Flushes | 199, taking 180 s (84% of the time) |
| Model bytes read back from the drive | 825 MB, 3.0 times the model |

The three read-backs are the per-chunk check during transfer (Q51 requires it), the digest of the
adopted shard, and the rehash before publication. The last was two passes before today's one-pass
change, so preparation read the model four times and now reads it three. Merging the remaining two
would save about one pass (roughly 4% of this run, more on a large model) and was not attempted. The
flushes are the real cost: about three per 4 MiB chunk plus the commit.

**Ollama download, `smollm:135m` (one 91.7 MB layer), 15:46**

| | Measured |
|---|---|
| Transfer | about 55 s, 1.7 MB/s |
| Flushes | 53, taking 49 s (89% of the time) |
| Read back from the drive | 91.9 MB, once (the per-chunk check Q51 requires) |

The run used the prepare operation, so after the transfer it ended FAILED at the preparation step
(the worker raised ValueError). The transfer figures above were taken before that point. Whether that
failure is expected for this model's file format was not investigated.

**Plain summary of the day.** No breakthrough. The gains came from removing repeated work: bytes read
three or four times, weights held at twice their stored size, checks redone. The limit stated in
Entry 2 is unchanged: a dense model larger than memory must be re-read from the drive on every word,
and one moving read point cannot do that at conversational speed.

**Other**

| | Before | After |
|---|---|---|
| Reading all 272 tensors of the 135M model, bytes already in the system cache | 7.5 s | 0.93 s |
| Drive bytes requested by one whole request on the 135M model | 1,988 MB | about 290 MB |
| Flushes in that request | 41 | 41–49, rising by two per earlier request (not changed; see section 7) |

### 5. Simulation for routed-expert models (pure computation, not a run on a real model)

Misses per word, 300 simulated words, second half counted; popularity follows a power law with
exponent alpha (0 = even use). Script: `expert_cache_sim.py` in the measurement folder.

| Layers | Experts | Chosen | Cache share | alpha | Previous rule | Expected-next-use | Keep-the-popular optimum | No cache |
|---|---|---|---|---|---|---|---|---|
| 48 | 128 | 8 | 25% | 0.0 | 288.6 | 289.6 | 288.4 | 384 |
| 48 | 128 | 8 | 25% | 0.8 | 221.4 | 155.7 | 151.5 | 384 |
| 48 | 128 | 8 | 25% | 1.2 | 152.1 | 90.8 | 88.2 | 384 |
| 48 | 128 | 8 | 10% | 1.2 | 229.0 | 159.7 | 163.3 | 384 |
| 48 | 128 | 8 | 50% | 0.8 | 129.1 | 88.7 | 81.1 | 384 |
| 24 | 64 | 8 | 25% | 1.0 | 104.6 | 71.3 | 69.9 | 192 |

With even use nothing helps, as Entry 2 section C predicted. With uneven use the new rule removes
30–40% of expert re-reads and sits within a few percent of the optimum. No routed model larger than
memory has been run on the drive, so this is DERIVED, not measured.

### 6. Floors that remain on this drive (DERIVED from L1, L2 and the measured rates)

- **First word from a cold start** needs the whole model once: S ÷ rate. For the 8.0 GB model that is
  about 240 s inside the image (measured: 247 s) and about 95 s directly on the disk. A serving process
  pays it once.
- **Each word when the model fits the cache** is set by memory, not the drive: 0.72 s for this
  4-billion-weight model held at stored width, 0.30 s held as 32-bit. Ten words a second on this Air
  therefore needs a model of roughly a third of a billion weights or fewer at stored width. DERIVED by
  scaling the measured figure in proportion to weight count.
- **Each word when the model exceeds the cache** needs (S − C) ÷ rate. With about 13 GB of cache on this
  Air, a dense 28 GB model would need 15 GB per word: about 10 minutes inside the image, about 3 minutes
  directly on the disk (the squeezed run above measured this law at 3.2 GB per word). Ten words a second on this drive allows about 2–9 MB of fresh reads per word.
  This is Entry 2's conclusion with today's numbers: a single moving read point cannot feed a dense
  model larger than memory at conversational speed. Models that fit the cache at stored width now run
  with no drive reads per word.

### 7. Found but not changed, because each alters a contract the ledger fixes

Each of these is a decision for Drew, with the arithmetic that bears on it.

1. **Where the cartridge sits.** The same disk reads 3.5–4 times faster directly than through the image
   file and flushes seven times faster (section 2). For the 4B model that is roughly 95 s instead of
   250–330 s to load, and roughly 10 s instead of 55–70 s to close a request. The image was chosen so
   that a remount could be proved without unplugging the disk. No code change is involved: Cassette
   already accepts a folder on the drive.
2. **Closing a request costs more with every request ever made.** Each request adds one file to the
   model's dependency list; the commit flushes every dependency and journals each flush, two flushes per
   file. Measured on the 135M cartridge: 41 flushes, then 45, then 47 as requests accumulated, at
   1.0–1.5 s each. After a hundred requests that is about 240 flushes per request. The flush count is
   part of the journal sequence the S06 test fixes. Three exact remedies exist: (a) send each dependency
   to the drive with an ordinary sync and let the journal record's own full flush, which empties the
   whole device cache, make both durable (halves the growing term); (b) journal the dependency loop once,
   since re-flushing after a crash is harmless (removes the journal half); (c) retire the saved context
   of finished requests from the model's root (removes the growth).
3. **Download speed is set by the checkpoint interval, not the network.** A checkpoint is flushed every
   4 MiB (Q51's default), so throughput is about 4 MiB ÷ flush delay: 2.9 MB/s measured on the 4B
   download while the network offered 4–9 MB/s, and 0.49 MB/s on a busier day against a 32 MB/s network.
   By L8, with a 1.4 s flush and an interruption about once an hour, the best spacing is about 100 s of
   transfer, around 3 GB at 30 MB/s; even 256 MiB would give roughly 25 MB/s. An earlier attempt to batch
   checkpoints was rejected by the source-profile verifier, which recomputes the per-chunk order, so this
   needs Q51 and that verifier amended together. Measured today on a 271 MB download-and-prepare:
   199 flushes took 180 of 213 s.
4. **Other programs' memory is not counted.** Q47 subtracts memory observed in use by other programs, but
   the live measurement reports zero for it. With other programs holding many gigabytes, an admitted run
   pushes the system into swap (swap in use rose from 4.5 GB to 8.9 GB this afternoon with two sessions
   running the 4B model at once). Counting it would be correct, and would also refuse runs that
   complete today, so it is a decision, not a repair.
5. **A page memo for the squeezed regime.** Computed from the 4B model's layout: remembering the last
   8 pages (32 MiB) would cut repeat page reads in the re-read region from 1.22 to 1.10 times the bytes
   needed. About a tenth of drive time per word in a regime that stays minutes per word; left out.
6. **A serving process reads the model twice at start**: once when the client listener first describes
   the model, with no runtime yet to receive the pages, and once to load. Requests after the first
   reuse the loaded weights. `ask` reads it once.

Another Claude session ("Cassette model paging performance") was tracing the same model today from
copies of the source, in `/Volumes/LaCie/drewwiberg-lacie/codex-runtime/cassette-trace-20261111`. Its
ledger reports the same manifest re-check cost and the same 20% over-read independently, and it is
testing a different lever: lossless compression of the stored 16-bit weights (about 71% of size in its
measurement). That lever changes the stored form and was left to that session.

A stray directory named `--help` exists at the top of the checkout from before this session; it was
left alone.
