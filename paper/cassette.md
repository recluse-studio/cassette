# Training a Language Model Where It Sits on an External Drive, with Every Byte Verified

## Abstract

Fine-tuning small language models on personal computers is now routine, but the state around the
arithmetic is handled loosely: models sit in caches under mutable names, training state is saved
occasionally to ordinary files, crashes lose work, and a trained adapter is not bound to the exact
model it was trained on. This paper describes Cassette, a system in which an external drive is the
sole durable home of a model's whole training life. Every object on the drive is named by the
BLAKE3 digest of its content and verified when read; every training update is committed by a fixed
order of write, read-back check, forced flush and atomic pointer publication; and the trained model
is a new content-addressed root whose parent is the exact base model. We train LoRA adapters on
SmolLM models of 135M, 360M and 1.7B parameters, downloaded at full precision from Ollama, using 250
Dolly examples on a MacBook Air with a 5 TB external hard disk. Held-out cross-entropy falls by 0.570
to 0.706 nats per token on all three models, with one-sided 95% paired-bootstrap upper bounds of at
most -0.467. An independent in-memory implementation with mlx-lm reaches the same trained model to
within 1.8e-5 per held-out example. Runs killed at their 500th update and resumed end with
bit-identical adapters. No model or training file reaches the internal disk. The cost is time:
training on the drive is 16 to 41 times slower than in memory, mostly because of forced flushes to a
spinning disk. We also report what failed, including an attempt to run models larger than memory by
compiling their weights, which was measured at 9,535 days for one matrix and withdrawn.

## Introduction

Fine-tuning a small language model on a personal computer is now routine. Adapter methods such as
LoRA [1] train a few hundred thousand numbers instead of billions, and array frameworks built
for laptop processors [2] run the arithmetic at useful speed. What has not kept pace is the
handling of everything around the arithmetic. A model is downloaded into a cache on the internal
disk under a mutable name; training state lives in memory and is saved to ordinary files now and
then; a crash loses the work since the last save, and a save interrupted by a crash or a full disk
can leave a file that looks complete but is not; and the trained adapter is a separate file that
names its base model in a configuration field, with nothing to stop it being applied to a different
base later. None of this is a problem for an experiment that runs once on a machine with a large
internal disk. It is a problem for someone who wants to keep their models and their training on a
drive they own and can carry, to stop and resume training freely, and to know afterwards exactly
which bytes produced a model.

This paper describes Cassette, a system built to make one claim true: a language model can be
trained where it sits on an external drive, with every byte verified. The drive (the cartridge)
holds every durable byte: the downloaded model, the training data, every intermediate training
state and the trained result. Every object on it is named by the digest of its content and checked
against that digest when it is read. Every training update is committed with a fixed save order
that survives a crash at any point. The trained model is a new content-addressed root whose parent
is the exact base model, so its identity changes if any byte of it or of its base changes. The
internal disk receives no model or training data at all.

The paper tests this claim on three sizes of one model family, SmolLM [3] at 135 million, 360
million and 1.7 billion parameters, downloaded at full precision from the Ollama registry
[4] and trained with LoRA on 250 examples from the Dolly instruction dataset [5] on a
MacBook Air with a 5 TB external hard disk. It asks four questions. Does training on the drive
change the model, in the sense of a held-out loss that falls by more than resampling noise? Does a
run that is killed partway and resumed end with exactly the same adapter as one that was not? What
does working from the drive cost compared with the same training held entirely in memory? And does
any model or training data reach the internal disk?

The answers are measured, not argued. On all three models, held-out loss fell by between 0.570 and
0.706 nats per token, and the one-sided 95% bootstrap upper bound on the change was at most -0.467.
An independent implementation of the same training in memory, using mlx-lm [6], reached the same
trained model to within $1.8 \times 10^{-5}$ per held-out example. Runs killed at their 500th update
and resumed ended with adapters bit-identical to the unbroken runs. The cost was time: on a
spinning disk whose forced flush takes a median of 1.44 s, training on the drive was 41 times
slower than in memory for the smallest model and 16 times slower for the largest. No model or
training file reached the internal disk.

The paper also reports what did not work, because several of its first plans failed under
measurement. The original aim was to run and train models larger than memory by compiling their
weights into an executable description; it was measured at 134 s per 2 by 2 block, or 9,535 days
for one matrix of a 160M model, and saved no bytes, so it was withdrawn and every result here uses
models that fit in memory. A training-memory bound refused the 1.7B model although it fits; a
streaming check refused to emit a partial character; a learning rate diverged on other data; swap
activity during the 1.7B work was not clean; and the first in-memory comparison followed a
slightly different update schedule and produced a gap that disappeared when the schedule was
matched. Each is reported with its numbers.

The contributions are, first, a system design in which the external drive is the sole durable home
of a model's whole training life, with verification on every read and an immutable, resumable
commit after every update (System design); second, a precise statement of the method the
experiments used, from the adapter and the loss to the digests and the save order (Mathematical
method); third, measurements on three model sizes of what such a design achieves and what it costs,
against an independent in-memory baseline (Results); and fourth, an account of the approaches that
failed (What failed). The work is in the tradition of content-addressed storage [7] and
crash-consistent application design [8], applied to the training state of language models;
the Related work section sets out what is and is not new.

## Related work

Cassette sits where six lines of work meet: running models whose weights live in slower storage,
training with less fast memory than the model needs, adapter fine-tuning, checkpointing and
crash-safe writes, content-addressed and verified storage, and training on personal and edge
devices. Each part below says what the prior work does, what it does not do, and where Cassette
differs. The section ends with a plain statement of what is new here and what is not.

### Running models from storage

A large body of work runs inference on models that do not fit in the fastest memory by moving
weights from a slower tier on demand. FlexGen [9] runs large language models on a single GPU
by placing weights, activations and the key-value cache across GPU memory, CPU memory and disk,
and searching for a placement and a block schedule that maximise throughput; it targets
throughput-oriented batch inference and accepts high latency per request. DeepSpeed-Inference
[10] combines multi-GPU parallelism with offloading to CPU memory and NVMe storage so that
models larger than aggregate GPU memory can be served. LLM in a flash [11] stores the weights in
flash and loads only what each token needs, using predicted sparsity in the feed-forward layers,
a sliding window of recently used neurons and a row-column bundled layout chosen to match how flash
reads best. PowerInfer [12] splits neurons into a small "hot" set that is kept on the GPU and
a large "cold" set that is computed on the CPU, exploiting the skewed activation of neurons, and
PowerInfer-2 [13] carries the idea to smartphones with neuron clusters, heterogeneous
processors and I/O pipelining from phone storage. For mixture-of-experts models, where only a few
experts run per token, Fiddler [14] executes cold experts on the CPU rather than copying their
weights to the GPU, MoE-Infinity [15] caches experts on personal machines according to their
activation patterns, and EdgeMoE [16] keeps non-expert weights in device memory while loading
experts from storage on mobile devices. STI [17] pipelines the loading of model shards from
storage with computation on edge devices. On the serving side, vLLM's PagedAttention
[18] borrows virtual-memory paging to manage the key-value cache in fixed-size blocks, showing
that operating-system ideas about paging carry over to model state.

These systems share three properties. They are inference systems: none of them computes gradients
or updates weights. They treat storage as a cache for a model that already exists elsewhere in a
trusted form, so they do not check the bytes they read against a content digest; a corrupted or
substituted block would be computed on silently. And they gain speed by approximation or
prediction in several cases (activation sparsity, hot and cold neurons, expert prediction), which
is acceptable for serving but changes the computation. Cassette differs on all three. Its purpose
is training, not serving; every byte it reads from the drive is checked against the digest named
by a content-addressed root before it is used; and it computes the exact source graph with no
sparsity or prediction. It is also far simpler in one respect that matters: in the experiments
reported here the weights fit in memory, so Cassette reads each weight once per operation and
keeps it, and it does not attempt the fine-grained streaming those systems perform. The one attempt
in this work to run a model larger than memory, described under What failed, did not work, and
this paper makes no claim to the problem these systems solve.

There is also a difference in what is measured. The systems above report tokens per second or
requests per second at a given memory budget, because their purpose is to make inference fast
enough to use. Cassette's experiments report the time and bytes of a fixed training job and,
above all, whether the result is the same model that an in-memory run produces. A throughput
comparison between Cassette and these systems would compare different things, and this paper does
not make one. The closest point of contact is architectural: both these systems and Cassette treat
the location of the weights as a property of the run that the software must manage explicitly,
rather than leaving it to the operating system's virtual memory. Cassette makes that decision once,
at admission, from a bound computed over the model graph; the systems above make it continuously,
from measured or predicted access patterns.

### Training with less memory than the model

Training needs memory for weights, gradients, optimiser state and activations, and a line of work
trades that memory for computation, communication or storage traffic. Gradient checkpointing
[19] stores only some activations and recomputes the rest during the backward pass, reducing
activation memory to the square root of the depth for one extra forward pass. vDNN [20]
virtualises GPU memory for training by moving activations to host memory during the forward pass
and bringing them back for the backward pass. SwapAdvisor [21] plans which tensors to swap
and when, together with operator scheduling and memory allocation, using a genetic search, and
Capuchin [22] decides between swapping and recomputation per tensor from measurements of the
running program. The ZeRO family removes redundancy across data-parallel workers: ZeRO [23]
partitions optimiser state, gradients and parameters across devices; ZeRO-Offload [24]
moves optimiser state and the optimiser step to the CPU so a single GPU can train much larger
models; and ZeRO-Infinity [25] extends the offload to NVMe storage, reaching models far
larger than aggregate GPU memory. FlashNeuron [26] offloads activations directly to an SSD
during training to permit larger batches, and Smart-Infinity [27] moves the parameter update
into computational storage devices so that the storage bandwidth bottleneck of NVMe offloading is
reduced. Other work shrinks the state itself: 8-bit optimisers [28] quantise optimiser
statistics block by block, and GaLore [29] projects gradients into a low-rank subspace so that
full-parameter training needs much less optimiser memory.

All of these treat storage as a scratch space for tensors whose authoritative copy is in memory.
Their goal is throughput or capacity, and their state on storage is not a durable record of the
training: if the process dies, the offloaded tensors are not a consistent checkpoint and are not
meant to be reused. They assume data-centre GPUs and fast NVMe, and none checks the integrity of the
bytes it reads back. Cassette's relationship to storage is the reverse. The drive holds the
authoritative copy of everything durable, every update is committed to it as an immutable,
verified checkpoint, and memory holds only the working copy for one operation. Cassette does not
reduce the memory of the computation itself beyond what adapter training already gives (no
recomputation, swapping or offloading of activations), and it is much slower per update than the
in-memory alternative (Table 2). Its memory admission is the one piece that overlaps this line of
work: it bounds the training peak from the graph before a run starts and refuses a run that does
not fit, rather than discovering the limit by running out of memory.

The hardware setting differs as well. The work above targets discrete GPUs, where device memory is
small and separated from host memory by an interconnect, so the main cost is moving tensors across
that boundary. Cassette runs on Apple silicon, where the CPU and GPU share one unified memory and
there is no device-to-host copy to schedule. The boundary that matters is between memory and the
external drive, which is far slower than either NVMe or an interconnect, and which Cassette crosses
for durability rather than for capacity. The techniques above would compose with Cassette rather
than compete with it: gradient checkpointing or activation offloading would lower the training
peak that Cassette's admission bounds, and nothing in the commit protocol depends on how the
gradient was computed.

### Adapter fine-tuning

Parameter-efficient fine-tuning adapts a large frozen model by training a small number of new
parameters. Adapter modules [30] insert small bottleneck layers into each transformer block
and train only those. Prefix-tuning [31] and prompt tuning [32] train continuous
vectors prepended to the input or to every layer, leaving the model untouched; prompt tuning
becomes competitive with full fine-tuning as the model grows. The observation that fine-tuning
has a low intrinsic dimension [33] motivates low-rank methods. LoRA [1] adds a trainable
low-rank product $BA$ to selected weight matrices, with $B$ initialised to zero so training starts
at the pretrained model, and merges the product into the weights after training at no inference
cost. Many variants followed. AdaLoRA [34] allocates rank across matrices adaptively during
training; DoRA [35] decomposes each weight into magnitude and direction and adapts the direction
with LoRA; QLoRA [36] trains LoRA adapters on a base model quantised to 4 bits, bringing the
fine-tuning of very large models within reach of a single GPU. (IA)$^3$ [37] scales activations
with learned vectors and shows that parameter-efficient fine-tuning can beat in-context learning
in accuracy and cost. A careful comparison of LoRA with full fine-tuning [38] finds that LoRA
learns less on the target domain but also forgets less of the base model's abilities. At serving
time, S-LoRA [39] serves thousands of LoRA adapters over one base model with unified paging of
adapter weights and the key-value cache.

Cassette uses the plainest member of this family on purpose: LoRA on four down projections, rank
8, plain SGD, one epoch. The contribution is not a better adapter. What these methods share, and
what Cassette relies on, is that the trainable state is small: 67,584 to 327,680 numbers here,
which makes it cheap to commit after every update. The methods themselves are silent on where the
training state lives, how it survives a crash, and how a trained adapter is tied to the exact base
model it was trained on; in common practice an adapter is a file of weights with a configuration
naming the base model by a mutable name. In Cassette the adapter is a set of content-addressed
pages in a root whose parent is the exact base root, so the trained model cannot be separated from,
or silently applied to anything other than, the base it was trained on.

### Checkpointing and crash-safe writes

Checkpointing in deep learning has been studied mostly as a cost to be reduced. CheckFreq
[40] makes checkpoints frequent and fine-grained by pipelining the snapshot of the model
state with computation and tuning the frequency online, so that a failure loses little work.
Check-N-Run [41] reduces the size of checkpoints for very large recommendation models by
writing only changed embedding rows and quantising them. GEMINI [42] keeps checkpoints in the
CPU memory of other machines in the cluster to make recovery fast, and Just-In-Time checkpointing
[43] checkpoints only when a failure occurs, using the redundancy of data-parallel replicas.
ByteCheckpoint [44] and DataStates-LLM [45] address the checkpointing of large
foundation models across many devices and storage back ends, with asynchronous, lazily flushed
writes. These systems aim to make checkpoints cheap at data-centre scale, and several deliberately
let the persisted state lag the training state to hide the cost.

Whether a checkpoint survives a crash depends on the file system and on how the application uses
it. The study of application crash consistency [8] showed that widely used applications, from
databases to version-control systems, make assumptions about the ordering and atomicity of file
system operations that do not hold on all file systems, and lose or corrupt data after crashes as a
result. Optimistic crash consistency [46] separates the ordering of writes from their
durability, adding primitives that let applications get ordering without paying for a flush.
Database recovery formalised the underlying discipline long ago: ARIES [47] uses a write-ahead
log so that a committed transaction survives a crash and an uncommitted one can be undone, with
precise rules about what must reach stable storage before what.

Cassette's commit protocol is a direct application of this older discipline to training state,
not a new one: write the pages, read them back and check their digest, force them to stable
storage, then publish a new root by an atomic rename of a pointer and force that too. What differs
from the deep-learning checkpoint systems is the goal. They minimise the cost of a checkpoint and
accept losing recent work; Cassette commits every update synchronously and accepts the cost
(a median of 1.44 s per forced flush on the drive used here; see What failed) so that a killed run resumes to
bit-identical adapters. To our knowledge, the work cited here does not report a test of the
property that a killed and resumed training run ends with the same bytes as an unbroken one,
which is the property Table 4 measures.

### Content-addressed and verified storage

Naming data by a digest of its content gives integrity, deduplication and immutable history
together. Merkle's hash trees [48] let a single digest authenticate a large structure.
Venti [7] built an archival block store in which the block's hash is its address, so writes are
once-only, duplicates coalesce, and corruption is detectable. The Low-Bandwidth Network File
System [49] identifies chunks by content to avoid sending data the other side already has, and the
Data Domain file system [50] made content-defined deduplication practical at the speed of
backup storage. Self-certifying file systems [51] put a key's hash in the path name so a client can
authenticate a server without a separate key infrastructure, and the SFS read-only file system
[52] serves content signed once offline and verified by untrusted replicas. ZFS checksums every
block in its parent pointer, giving end-to-end integrity, and a study of its behaviour under
injected corruption [53] found it robust to many disk faults while noting gaps in memory. IPFS
[54] applies content addressing to a global peer-to-peer file system with versioned Merkle
directed acyclic graphs. The hash functions underneath have kept improving; BLAKE2 [55] was
designed to be faster than MD5 while remaining secure, and Cassette uses its successor BLAKE3 for
every digest.

None of these systems is about machine learning, and the model-distribution tools in common use
apply content addressing only at the edge: registries such as Ollama's [4] name model layers by
SHA-256 digests and verify them on download, after which the model is a file whose integrity is no
longer checked. Cassette carries content addressing through the whole life of a model: the
download is verified layer by layer; the model becomes a root of digest-named pages; every read
during training checks its digest; every training update is a new root whose parent is the last;
and the trained model's identity is a digest that changes if any byte of it, or of its base,
changes. In that sense it is a direct descendant of Venti and of Merkle trees applied to training
state, and its contribution is the application, not the mechanism.

Verification matters more for models than its absence in common tooling suggests. A model file is
a large binary whose correctness cannot be judged by looking at it: a flipped bit in a weight, a
truncated download or a substituted file all yield a model that still runs and still produces
plausible text. Without a digest check at the point of use, a training run on such a file produces
an adapter that silently encodes the corruption, and its provenance cannot later be established.
Binding the trained model's identity to the digests of its base and its training state means that
any later user can establish which exact bytes produced it, which is the property that the
content-addressed archival and file-system work cited above sought for stored data.

### On-device and edge training

Training on the device that holds the data is motivated by privacy, personalisation and cost.
Federated learning [56] trains a shared model across many devices that each keep their data,
exchanging only model updates. Work on very small devices attacks memory directly: TinyTL [57]
freezes the weights and trains only biases and a small residual module because activation memory,
not parameter count, limits training; On-Device Training Under 256KB Memory [58] fits
training into a microcontroller's memory with quantisation-aware scaling and sparse updates; POET
[59] schedules rematerialisation and paging to flash so that training fits on tiny devices within
an energy budget; and PockEngine [60] compiles sparse back-propagation graphs ahead of time
for efficient fine-tuning on edge devices. Mandheling [61] uses mixed precision and the
phone's DSP to speed up on-device training. For language models, MeZO [62] fine-tunes with only
forward passes, using a zeroth-order gradient estimate, so training needs no more memory than
inference, and FwdLLM [63] applies forward gradients to federated fine-tuning of language models
on mobile devices.

These systems make training possible where it was not, mostly by changing the computation:
sparse or partial updates, low precision, zeroth-order gradients, or graph compilation. They
generally keep training state in device memory or flash under the system's normal file handling
and do not treat crash consistency or the provenance of the trained model as part of the problem.
Cassette's setting is a laptop with an external drive rather than a phone or a microcontroller,
and it does not change the computation at all: it computes the exact gradient of the exact
objective in FP32, and its in-memory comparison reaches the same model (Table 2). What it adds to
this line of work is the storage discipline: a personal device trains a model whose every durable
byte is on a removable drive, verified, versioned and resumable, and the internal disk receives no
model or training data.

The personal-computer setting has its own constraints that the device-training literature does not
address directly. A laptop's internal disk is small, expensive to replace and often synchronised to
cloud storage; a removable drive is cheap, large and can be moved between machines, but it can also
be unplugged at any moment, goes to sleep, and on a spinning disk is slow to flush. Training whose
state lives on such a drive must therefore tolerate disconnection and resume exactly, and must
never quietly fall back to the internal disk. These are the properties the experiments test, and
they are what distinguishes Cassette's goal from that of the systems above, which aim to make the
computation fit rather than to make its state durable and portable.

### What is new here and what is not

Nothing in Cassette's numerical method is new. The model architecture [64, 65, 66, 67, 68], the adapter [1], the optimiser, the loss and the statistics [69, 70] are
standard, and the experiments use them in their simplest forms. The storage mechanisms are not new
either: content addressing [48, 7], forced flushes and atomic pointer publication
[8, 47], and resumable transfers are decades old.

What is new is their combination and the measurement of its consequences. As far as the works
reviewed here show, Cassette is the first system to run language-model training with the external
drive as the sole durable home of the model, the data, the training state and the trained result,
with every byte verified by digest on every read, every update committed as an immutable root, and
the trained model bound by identity to its exact base. The paper's measured findings are also new:
that training on such a drive reaches the same model as training in memory, to within
$1.8 \times 10^{-5}$ per example; that a killed run resumes to bit-identical adapters; what the
discipline costs on a spinning disk (16 to 41 times slower than memory at these sizes); and the
failures described below, including that the original plan for models larger than memory did not
work. The system does not run models larger than memory, does not train faster than the in-memory
alternative, and does not reduce the memory of the computation beyond what adapter training
already does.

## Mathematical method

This section states, in equations, exactly what the experiments computed. Every definition is
taken from the code that produced the results (`pager.py`, `trainer.py`, `store.py` and the
stage helper `tests/stage_experiment.py`) and from the project's mathematical record (`MATHS.md`);
nothing here describes a variant that was not run.

### Model and adapter parameterisation

The three models are SmolLM instruction models [3] with the LLaMA decoder architecture
[65]: a token embedding, $L$ identical blocks, a final RMS normalisation [68] and an
output projection to the vocabulary. Each block applies RMS normalisation, causal multi-head
attention with rotary position embeddings [66], a residual connection, a second normalisation
and a gated feed-forward network with the SiLU gate [67], followed by a second residual
connection [64]. Write the feed-forward network of block $\ell$ as

$$
\mathrm{FFN}_\ell(h) = W^{\mathrm{down}}_\ell \bigl(\operatorname{silu}(W^{\mathrm{gate}}_\ell h) \odot W^{\mathrm{up}}_\ell h\bigr),
\qquad W^{\mathrm{down}}_\ell \in \mathbb{R}^{d \times m},
$$

where $d$ is the hidden width and $m$ the intermediate width ($d = 576, 960, 2048$ and
$m = 1536, 2560, 8192$ for the 135M, 360M and 1.7B models). All base weights $\theta$ are frozen.
The trainable parameters are a low-rank adapter [1] on the down projection of the last four
blocks, $\ell \in \mathcal{A} = \{L-4, \dots, L-1\}$:

$$
\widetilde W^{\mathrm{down}}_\ell = W^{\mathrm{down}}_\ell + s\, B_\ell A_\ell,
\qquad A_\ell \in \mathbb{R}^{r \times m},\quad B_\ell \in \mathbb{R}^{d \times r},\quad r = 8,\ s = 1 .
$$

The factors are initialised so that training starts exactly at the base model: every entry of
$A_\ell$ is drawn independently from $\mathcal{N}(0, 1/m)$ by a seeded generator (seed 20261206),
in a fixed order of layers, and $B_\ell = 0$, so $B_\ell A_\ell = 0$ at step zero. The adapter has
$|\mathcal{A}|\, r (d + m)$ parameters: 67,584 for 135M, 112,640 for 360M and 327,680 for 1.7B.
All arithmetic is in 32-bit floating point; the F16 weights from the source file are widened to
FP32 when they are read.

### Training objective

A training example is a token sequence $x = (x_1, \dots, x_T)$ rendered with the model's chat
template, with a mask $\mu_t \in \{0, 1\}$ that is 1 exactly on the tokens of the response and 0 on
the instruction, the context and the template. With $p_\theta(\cdot \mid x_{<t})$ the model's
next-token distribution, the loss of one example is the mean token cross-entropy over the
response:

$$
\mathcal{L}(\theta, A, B; x, \mu) = -\frac{1}{\sum_{t=2}^{T} \mu_t} \sum_{t=2}^{T} \mu_t \log p_{\theta, A, B}(x_t \mid x_{<t}).
$$

Training is plain stochastic gradient descent with one example per update. The adapter windows are
updated one at a time: for the current example, the gradient is taken with respect to the factors
of one block $\ell$ while the other adapted blocks use their factors from the start of that
example, and the update is

$$
(A_\ell, B_\ell) \leftarrow (A_\ell, B_\ell) - \eta\, \nabla_{(A_\ell, B_\ell)} \mathcal{L}(\theta, A, B; x, \mu),
\qquad \eta = 1.0 .
$$

After the four windows of an example have been updated, the four new factor pairs replace the old
ones together and the cursor moves to the next example. With 250 training examples, four windows and
one epoch, a run performs $250 \times 4 = 1{,}000$ updates. The in-memory comparison runs exactly
this schedule.

### Held-out cross-entropy score

The score of a model is its mean response cross-entropy over the 50 held-out examples
$\mathcal{H}$, computed by the same objective with the adapter set to zero (for the base model) or
to the trained factors:

$$
S(\theta, A, B) = \frac{1}{|\mathcal{H}|} \sum_{(x, \mu) \in \mathcal{H}} \mathcal{L}(\theta, A, B; x, \mu).
$$

Lower is better. A model that assigns probability $q$ to each response token on average scores
$-\log q$; the change from 2.986 to 2.415 for the smallest model therefore means the geometric mean
probability of the correct response token rose from $e^{-2.986} \approx 0.050$ to
$e^{-2.415} \approx 0.089$.

### Paired bootstrap test

Each held-out example $i$ has a base loss $b_i$ and a trained loss $t_i$. The test statistic is the
mean paired difference

$$
\bar\delta = \frac{1}{n} \sum_{i=1}^{n} (t_i - b_i), \qquad n = 50 .
$$

The paired bootstrap [69, 70] resamples the $n$ differences with replacement $K = 10{,}000$
times from a generator seeded with 20261206, and sorts the resampled means
$\bar\delta^{*}_{(1)} \le \dots \le \bar\delta^{*}_{(K)}$. The one-sided 95% upper confidence bound
is the 9,501st of them,

$$
U_{0.95} = \bar\delta^{*}_{(\lfloor 0.95 K \rfloor + 1)},
$$

and training is declared to have lowered held-out loss only if $U_{0.95} < 0$. The seed and the
number of trials are fixed in the acceptance test before any result is computed.

### Digests and identities

Every stored object is named by its content. The digest of a byte string $u$ is

$$
D(u) = \text{``blake3:''} \,\Vert\, \mathrm{hex}\bigl(\mathrm{BLAKE3}(u)\bigr),
$$

and a structured value $v$ (a manifest, a root, an adapter page) is first serialised by the JSON
Canonicalization Scheme of RFC 8785, $C(v)$, so that equal values always have equal bytes and
therefore equal digests, $D(C(v))$. A model's identity is the digest of its identity record: the
source kind and alias, the canonical locator, the immutable revision (for Ollama, the SHA-256
manifest digest), and the digests and sizes of every resolved artifact:

$$
I = D\bigl(C(\text{source}, \text{locator}, \text{revision}, \{(\text{artifact}_j, \text{digest}_j, \text{size}_j)\}_j)\bigr).
$$

A cartridge root is a canonical manifest that names its pages by digest, its parents by root digest
and the identity it carries; its own name is $R = D(C(\text{root}))$. A trained model is a new root
whose parent is the base root and whose pages include the adapter pages, so its identity and root
digest differ from the base model's while the base pages are shared, not copied. The adapter digest
used to compare two runs is the SHA-256 of the concatenated canonical adapter pages in window order,

$$
\Delta = \mathrm{SHA256}\bigl(C(A_{\ell_1}, B_{\ell_1}, s) \,\Vert\, \dots \,\Vert\, C(A_{\ell_4}, B_{\ell_4}, s)\bigr),
$$

so two runs have the same $\Delta$ exactly when every adapter number is bit-identical.

### The save order that makes a killed run resume to the same bytes

Each update ends in a checkpoint. Let $P_k$ be the pages written by update $k$ (the new adapter
factors and the training state: cursor, window, losses and seed), $R_k$ the root that names them,
and $G$ the generation pointer, the one small file that says which root is current. The store
commits update $k$ in this order:

$$
\text{write } P_k \;\to\; \text{read back and check } D(P_k) \;\to\; \mathrm{F\_FULLFSYNC} \;\to\; \text{write } R_k \;\to\; \text{rename } G \mapsto R_k \;\to\; \mathrm{F\_FULLFSYNC}.
$$

`F_FULLFSYNC` is the macOS call that asks the drive to move its cache to stable media, and the
rename of $G$ is atomic on APFS. If the process is killed at any point, $G$ names either $R_{k-1}$
or $R_k$, and in both cases every page it names was on the medium with its digest checked before
$G$ could name it. Resumption reloads the root that $G$ names, verifies it, and continues from its
cursor. Because the update is a deterministic function of the stored factors, the stored cursor
and the fixed example order,

$$
(A, B)_{k+1} = F\bigl((A, B)_k,\, x_{c(k)},\, \ell_{w(k)}\bigr),
$$

and the floating-point operations run in the same order on the same device, a run resumed from
$R_k$ computes the same $(A, B)_{k+1}, \dots, (A, B)_{1000}$ as an unbroken run, and therefore the
same $\Delta$. The experiments test this directly: they stop a run with SIGINT at update 500, resume
it, and compare $\Delta$ with an unbroken run.

### Memory admission

Training starts only if its declared peak fits the memory budget of the machine. With $M$ the
physical memory and $W_{\mathrm{rec}}$ the working-set size recommended by the GPU driver, the
budget is

$$
M_{\mathrm{adm}} = \min\bigl(M - \max(4\,\mathrm{GiB},\, M/4),\; 0.9\, W_{\mathrm{rec}}\bigr).
$$

The declared training peak is the inference peak $P_{\mathrm{decl}}$ (the FP32 weights once, the
key-value cache, the activations of one pass and fixed allowances), plus the activations retained
for the backward pass, doubled for the gradients that flow back through them, plus three adapter
windows:

$$
P_{\mathrm{train}} = P_{\mathrm{decl}} + 2 \cdot 4\, T \Bigl(\sum_{v \in V} w_v + \sum_{v \in V_{\mathrm{attn}}} h_v T\Bigr) + 3\, |\text{window}|,
$$

where $T$ is the longest sequence in the run, $w_v$ the output width of graph node $v$ and $h_v$ the
number of heads of attention node $v$. The run is admitted only if
$P_{\mathrm{train}} \le M_{\mathrm{adm}}$.

## System design

Cassette is one Python process that runs on an Apple silicon Mac and keeps everything durable on an
external drive, which it calls the cartridge. It has six parts, each the only owner of its kind of
state. The store owns every byte on the cartridge. Sources fetches models and datasets. The pager
runs models. The trainer owns training state. The broker accepts requests, gives each operation one
durable record and runs it. A thin command-line program turns user commands into broker requests.
Imports run only downward, from the command line to the broker to the three components to the
store, and the three components never import each other: they exchange only objects committed to
the store and operations dispatched by the broker. A tool in the repository, the ledger, checks this
import graph, the one-writer rule for every on-disk object type, and the rule that only the pager
and the trainer may call the numerical runtime. The system authors no numerical kernels; it calls
MLX [2] for every matrix operation and for automatic differentiation. At the time of the
experiments it was 18,109 lines of authored executable Python, with nine direct dependencies.

### The cartridge

The cartridge is an APFS volume on the external drive. In the experiments it is an APFS disk image
on a 5 TB LaCie Rugged drive connected by USB-C to a MacBook Air (M4, 24 GB of unified memory). The
store writes four kinds of object: content segments, which hold source bytes such as a model file;
pages, which hold canonical structured data such as adapter factors and training state; roots,
which are canonical manifests that name pages and segments by digest; and generation pointers,
which say which root is current. A root's name is the BLAKE3 digest of its canonical bytes, so a
root cannot change without changing its name, and every page a root names is checked against its
digest when it is read. Roots name their parents, so the history of a model, from its download
through every training update, is a chain of immutable roots. Objects that are equal are stored
once; a trained model shares every base-weight byte with the model it came from.

Every durable write follows the order given in the previous section: the bytes are written, read
back and checked, flushed with `F_FULLFSYNC`, and only then named by a new root, which is published
by an atomic rename of the generation pointer and flushed again. Nothing is trusted by its file
name, size or modification time: after a disconnection, sleep or remount, the store re-verifies the
root before it serves another byte. Before every write the store computes the exact number of bytes
the next atomic step will claim and checks that the volume can hold it, so a full drive stops an
operation at a step boundary rather than in the middle of one.

### Getting models and data onto the drive

Every model in this paper comes from the Ollama registry [4]. Sources resolves a tag such as
`smollm:1.7b-instruct-v0.2-fp16` to its manifest, records the manifest's SHA-256 digest as the
model's immutable revision, and downloads each layer with HTTP range requests directly into
store-granted space on the cartridge, checking each layer against the SHA-256 digest that the
manifest names. A transfer that is interrupted resumes from its last durable checkpoint; the
experiments exercise this by detaching the cartridge partway through each download and attaching
it again. The model file is GGUF, the format of llama.cpp [71]. Cassette reads the GGUF
header itself, maps each tensor to a span of the stored segment, and records the map in the model's
root; the full-precision files used here hold F16 weights, which are widened to FP32 when read. The
training data, the Databricks Dolly 15k instruction set [5], is fetched from its GitHub
repository at a pinned commit and stored on the cartridge with its SHA-256 digest.

### Running a model

The pager turns a model root into an executable graph: an embedding, then for each block a
normalisation, the query, key and value projections, attention, an output projection, a residual
addition, a second normalisation, the gate and up projections, the SiLU activation, their product,
the down projection and a second residual addition, and finally a normalisation and the output
projection. The graph is data, recorded in the root, and the same code runs all three models;
there is no branch on model family. Each weight is read from the cartridge through the store,
checked against its page digests, and held in memory for the rest of the operation. GGUF stores the
query and key rows of rotary attention interleaved by pairs; the pager restores the order each head
expects with a pure row permutation as it reads them. Generation streams text through the source
model's own tokenizer and chat template, and a local endpoint (`cassette serve`) speaks the Ollama
HTTP interface, so the unmodified `ollama` command-line client can chat with a model on the
cartridge, including a trained one.

### Training on the drive

A training job is prepared once and then advanced one update at a time. Preparation renders every
example, fixes their order, initialises the adapter factors, computes the memory admission of the
previous section, and commits all of it as a checkpoint root on the cartridge. From then on, an
update reads the current checkpoint, asks the pager for the loss and the gradient of one adapter
window on one example, applies the SGD update in the trainer, and commits a new checkpoint root
with the new factors, the advanced cursor and the loss. The pager returns its gradient as a receipt
whose digest binds the base root, the example, the adapter window and the objective; the trainer
refuses a receipt that does not match the checkpoint it is advancing, so a gradient cannot be
applied to the wrong state. When the last update is committed, the trainer publishes the trained
model as a new root whose parent is the base root.

The broker runs the job as one operation with a durable record keyed by an idempotency key. If the
process is killed, the next request with the same key finds the operation, loads the last committed
checkpoint and continues; because preparation is deterministic, the same key also reproduces the
same prepared job. Only one process may own a cartridge's operations at a time; a second one is
told the cartridge is busy.

### Errors

Every failure is reported as one of a fixed set of typed errors, each naming the object, the
invariant that failed and whether a retry can help. There are no silent fallbacks: if a check
fails, the operation stops with its error and does not substitute a lower-precision path, a
smaller model or a cached answer. Two of the failures reported in this paper surfaced exactly this
way: a memory admission that refused the 1.7B model, and a tokenizer check that refused to emit a
partial character.

## Experimental method

### Questions

The experiments ask four questions. Does training on the drive change the model, in the sense of a
held-out loss that falls by more than resampling noise? Does a run that is killed partway and resumed
end with exactly the same adapter as one that was not? What does working from the drive cost,
compared with the same training held entirely in memory? And does any model or training data land
on the Mac's internal disk?

### Hardware and software

All runs used one MacBook Air with an Apple M4 chip and 24 GB of unified memory, running macOS
27.0.1, and one 5 TB LaCie Rugged external drive connected over USB-C. The drive is sold as a hard
disk. The cartridge was a 2 TB APFS disk image on that drive. Cassette ran under Python 3.13 with
MLX 0.31.0. The in-memory comparison ran mlx-lm 0.32.2 with MLX 0.32.5 [2, 6] in a separate
virtual environment on the external drive, so it shared no code or dependency with Cassette.

### Models

Three SmolLM instruction models were downloaded from the Ollama registry at full precision:
`smollm:135m-instruct-v0.2-fp16`, `smollm:360m-instruct-v0.2-fp16` and
`smollm:1.7b-instruct-v0.2-fp16`. Their GGUF files are 270,898,452, 725,554,144 and 3,424,736,288
bytes. The three use the same tokenizer and chat template, so the same examples render to the same
token sequences on each.

### Data

The examples are drawn from Databricks Dolly 15k [5], 15,013 human-written instruction and
response pairs released under CC BY-SA 3.0, fetched from GitHub at commit `2305eb7f`. With seed
20261206 the lines were shuffled, each was rendered with the instruction, any context and the
response in the model's chat template, and examples longer than 384 tokens were skipped, until
250 training and 50 held-out examples had been chosen. The 250 training examples hold 35,152
tokens, of which 18,411 are response tokens that carry loss. The same 300 example identifiers were
used for all three models, in the same roles, and the stage test checks that the dataset record is
identical.

### Training

Each model was trained as described in the Mathematical method: rank-8 adapters on the down
projection of its last four blocks (blocks 26 to 29 of 30 for 135M, 28 to 31 of 32 for 360M and 20
to 23 of 24 for 1.7B), one epoch, SGD with learning rate 1.0 and no momentum, 1,000 updates. The
learning rate was chosen for the 135M model in an earlier stage of this work and kept for the
larger models so that the three runs differ only in model size. Each model was trained twice on the
drive under two idempotency keys. The first run was left alone. The second was stopped with SIGINT
once it had committed 500 updates (502 for 135M, where the signal arrived between checks), and then
started again with the same key, which resumed it from its last checkpoint to the end.

### Measurements

For each model the experiments record: the held-out score before and after training (the
untrained score is computed by Cassette with a zero adapter on the downloaded root); the paired
bootstrap bound on the change; the wall-clock time of the unbroken run, from the start of
preparation to the publication of the trained root; the bytes the run added to the cartridge,
measured with `du` before and after; the adapter digest of both runs; and five held-out questions
answered by the base and the trained model through Cassette's generation path.

### In-memory comparison

To separate the cost of the drive from the cost of the computation, the same training was run in
ordinary memory with mlx-lm [6]. Each Ollama GGUF already on the cartridge was converted
locally to FP32 safetensors (Cassette's own GGUF header reader supplied tensor names and shapes,
and the query and key rows were restored to the order mlx-lm expects), so no second download was
made. The comparison uses mlx-lm's `LoRALinear` on the same four down projections, with its factors
set from the same seeded draws ($A_\ell^{\top}$ and $B_\ell^{\top}$ in mlx-lm's layout), and
reproduces Cassette's schedule: the same 250 examples in the same order, the same masked loss, and
for each example one gradient per adapter window, each taken with every adapter at its
start-of-example value, with the four updates applied together when the example ends. A first
version of the comparison applied each window's update before computing the next window's gradient;
it was replaced because that is a different schedule, and its numbers are not reported as the
comparison. A run is accepted only if its untrained held-out loss equals
Cassette's, which checks that the conversion produced the same model. The comparison records its
time, excluding model loading, and its held-out loss after training.

### Internal disk

Before the downloads, a marker file was created on the internal disk. After the last run, every
file over 50 MB under `/Users`, `/private/var` and `/tmp` modified after the marker was listed and
classified by its first bytes (GGUF or safetensors headers) and its extension. Cloud-storage
placeholder folders, which Cassette never writes and which take hours to list, were excluded by
name. Files the user account could not read were recorded and classified by name.

### Memory

The peak memory of Cassette's training objective was measured on each model with MLX's own peak
counter, on the three longest examples and on the first and last adapter window, and compared with
the admission bound. macOS swap use and cumulative swap-outs were read with `sysctl` and `vm_stat`
before and after the runs.

## Results

### Training on the drive lowers held-out loss on all three models

Table 1 gives the held-out score of each model before and after training on the drive, with the
paired bootstrap bound. All three changes are far below zero: the upper end of the one-sided 95%
interval is at most -0.467, against a mean change between -0.570 and -0.706. Every held-out example
improved for 135M and 1.7B. For 360M, 49 of the 50 improved and one became worse by 0.026.

| Model | Base loss | Trained loss | Mean change | 95% upper bound | Examples improved |
|---|---|---|---|---|---|
| `smollm:135m-instruct-v0.2-fp16` | 2.986 | 2.415 | -0.571 | -0.4674 | 50 of 50 |
| `smollm:360m-instruct-v0.2-fp16` | 2.898 | 2.192 | -0.706 | -0.5788 | 49 of 50 |
| `smollm:1.7b-instruct-v0.2-fp16` | 2.575 | 2.005 | -0.570 | -0.4749 | 50 of 50 |

Table 1. Held-out mean response cross-entropy (nats per token) on the same 50 Dolly examples,
before and after 1,000 SGD updates on the drive. The bound is the one-sided 95% upper bound of the
mean paired change from 10,000 bootstrap resamples (seed 20261206).

The larger the model, the lower both its starting and its finishing loss, as expected; the size of
the improvement does not grow with the model, because the adapter is a small, fixed fraction of
each model (four rank-8 factor pairs: 67,584, 112,640 and 327,680 trainable numbers) and one epoch
of 250 examples is a short run.

### Drive and memory reach the same model

Table 2 compares each drive run with the same training held in memory by mlx-lm. The two
implementations share no code: Cassette reads its weights from verified pages on the drive and
commits every update there, while mlx-lm loads a locally converted copy of the same weights and
keeps everything in memory. Both start from the same untrained score, which checks the conversion,
and they finish at the same score to three decimals. Example by example, the largest difference
between the two trained models' losses is $2.9 \times 10^{-6}$ for 135M, $4.5 \times 10^{-6}$ for
360M and $1.8 \times 10^{-5}$ for 1.7B, the size expected from two different FP32 implementations of
the same arithmetic.

| Model | Trained loss on the drive | Trained loss in memory | Drive time | Memory time | Ratio |
|---|---|---|---|---|---|
| `smollm:135m-instruct-v0.2-fp16` | 2.415 | 2.415 | 3,283 s | 80.2 s | 41 |
| `smollm:360m-instruct-v0.2-fp16` | 2.192 | 2.192 | 4,615 s | 187.1 s | 25 |
| `smollm:1.7b-instruct-v0.2-fp16` | 2.005 | 2.005 | 7,177 s | 460.7 s | 16 |

Table 2. The same 1,000 updates on the drive (Cassette) and in memory (mlx-lm 0.32.2). Drive time
runs from the start of preparation to the publication of the trained root; memory time excludes
model loading (9.4 s, 18.3 s and 73.1 s).

### What the drive costs

Working from the drive is slower by a factor of 41 for the smallest model and 16 for the largest
(Table 2). Per update, the drive runs take 3.28 s, 4.62 s and 7.18 s, while the in-memory runs take
0.08 s, 0.19 s and 0.46 s. The difference between them, 3.20 s, 4.43 s and 6.72 s, grows much more
slowly than the model: the 1.7B model has 12.6 times as many weight bytes as the 135M model, but its
per-update overhead is 2.1 times as large. This is consistent with a fixed cost per update that is
dominated by the durable commit (each commit ends in forced flushes, measured at a median of
1.44 s each on this cartridge image) and the checks around it, plus a part that grows with the adapter state that is
written. The ratio falls as the model grows because the computation grows and the commit cost
does not.

Table 3 gives the bytes each unbroken run added to the cartridge. They are dominated by the
per-update checkpoint: about 589 KB, 869 KB and 2.15 MB per update, each of which holds the new
adapter factors, the training state and a new root. The base weights are never copied; the trained
model shares every base-weight byte with the downloaded one.

| Model | GGUF file | Bytes written by training | Per update | Preparation |
|---|---|---|---|---|
| `smollm:135m-instruct-v0.2-fp16` | 270,898,452 | 589,426,688 | 589 KB | 1.48 s |
| `smollm:360m-instruct-v0.2-fp16` | 725,554,144 | 869,109,760 | 869 KB | 7.97 s |
| `smollm:1.7b-instruct-v0.2-fp16` | 3,424,736,288 | 2,152,173,568 | 2.15 MB | 4.26 s |

Table 3. Bytes on the cartridge. The training bytes are the growth of the cartridge during the
unbroken run, measured with `du`.

### A killed run resumes to the same bytes

Each model was trained a second time, stopped with SIGINT after 500 committed updates (502 for
135M), and resumed under the same idempotency key. In every case the stopped process exited with
code 130 and left its operation recorded as running; the resumed process found it, loaded the last
committed checkpoint, finished the remaining updates and exited normally. Table 4 compares the
adapter digests.

| Model | Stopped after | Unbroken adapter digest | Resumed adapter digest | Equal |
|---|---|---|---|---|
| `smollm:135m-instruct-v0.2-fp16` | 502 | `sha256:1af2024b…00aa` | `sha256:1af2024b…00aa` | yes |
| `smollm:360m-instruct-v0.2-fp16` | 500 | `sha256:de2e9da9…2efa` | `sha256:de2e9da9…2efa` | yes |
| `smollm:1.7b-instruct-v0.2-fp16` | 500 | `sha256:07918f5d…e5b8` | `sha256:07918f5d…e5b8` | yes |

Table 4. Adapter digests of the unbroken and the killed-and-resumed run. Equal digests mean every
adapter number is bit-identical.

The resumed runs also published the same trained root as the unbroken runs (for 1.7B,
`blake3:3c00b210…6ab8`), because the root is named by its content. Their second halves wrote only
40,960, 53,248 and 122,880 bytes: the pages they produced already existed, written by the unbroken
run, so the store kept one copy.

### The trained models answer differently, not necessarily better

For each model, five held-out questions were answered by the base and the trained model through
Cassette's own generation path, and all fifteen answers changed. The change is in style more than
in knowledge. Asked who invented calculus, the base 135M model began "What a great question!" and
gave a long survey; the trained model answered in two sentences, in the brief style of the Dolly
responses, and named Archimedes, which is wrong. The trained 360M model named Newton and Leibniz,
as its base model did. Lower held-out loss here means the model predicts Dolly-style responses
better; it is not a measure of factual accuracy, and this paper makes no claim about accuracy.

### Nothing reached the internal disk

The scan after the last run found no GGUF, safetensors or other model-format file over 50 MB
modified on the internal disk since the experiments began. The 24 large files it did find belong to
other programs (application updates, cloud-drive databases, version-control packs and assistant
session logs) and the operating system's own sleep image, which the scan could not read and
classified by name.

### Memory

The measured peak memory of Cassette's training objective was 0.97 GB, 1.97 GB and 8.00 GB for the
three models, against admission bounds of 4.57, 6.63 and 15.40 GB and an admitted budget of
17.16 GB. During the 1.7B drive run the Cassette process held 8.6 GB. Swap behaviour during the
1.7B work is reported under What failed.

## What failed

This section reports the approaches and assumptions that did not survive measurement. Each is
reported with the number that settled it, so that nothing in the Results depends on it.

### Running a model larger than memory by compiling it

The original aim of this work was to run and train models larger than the Mac's memory by turning
the weights on the drive into a compiled description that could be executed a piece at a time. The
compiled path rewrote the output matrix in exact rational arithmetic, one 2 by 2 block (a window)
at a time, and saved each block durably before starting the next. On 10 November 2026 it was run
unchanged on a real 160M-parameter model whose output matrix is 32,000 by 768. That matrix has
6,144,000 windows. Capturing the reference behaviour for one 34-token prompt took 239.4 s and
produced 222,702,746 bytes of observations. Compiling two windows took 268.18 s, or 134.09 s per
window, which projects to 9,535 days for the whole matrix. Each window's description is 16 bytes,
the same size as the four FP32 numbers it describes, so the finished description would have saved
no bytes at all. The path transformed only the output matrix, and the compiled runtime accepted
only the exact prompt that had been observed. It could therefore not run a model larger than
memory, and it was withdrawn. Every result in this paper uses models whose FP32 weights fit in
memory; the drive holds every durable byte, but the weights are read from it into memory for the
run.

### Fast saves on a spinning disk

Every durable write ends with `F_FULLFSYNC`. On 11 November 2026 the latency of one forced flush
after a 4 KiB write was measured eight times at each of two locations. On the cartridge image on
the LaCie drive the median was 1.44 s (minimum 0.81 s, maximum 2.28 s); on the LaCie volume
directly it was 0.20 s (0.15 s to 0.29 s). The drive is sold as a hard disk, and macOS reports no
media type for it. At 1.44 s per flush, anything that saves once per generated token cannot reach
one token per second, so the planned target of ten tokens per second with per-token durability
cannot be met on this drive. Training saves once per update instead. In the 135M run, 1,000 updates
with their checkpoints took 3,283 s, 3.28 s each, so the flush is a large share of every step.
Speed on a spinning disk is therefore not claimed.

### A training-memory bound that refused a model that fits

The first attempt to score the 1.7B model stopped with the typed error `MEMORY_BUDGET_EXCEEDED`.
The training admission at the time charged four complete copies of the model's declared peak,
41.8 GB, against 17.2 GB admitted on a 24 GB machine. The real peak of the same objective, measured
with MLX's peak-memory counter on the three longest examples, was 8.00 GB. The factor of four had
no derivation: the project's own memory contract counts the weights once. It was replaced by the
bound given in the Mathematical method, which counts the retained activations from the graph. The
new bounds are 4.57, 6.63 and 15.40 GB against measured peaks of 0.97, 1.97 and 8.00 GB for 135M,
360M and 1.7B. The new bound is still an estimate with a margin, not a proof: the margin shrinks as
the model grows (the measured peak is 21%, 30% and 52% of the bound), and the paper makes no claim
for models beyond the three measured.

### A partial character in streamed text

The 360M model's first answer stopped with `CAPABILITY_MISMATCH`: "source tokenizer cannot emit a
stable append-only text delta". The model's byte-level tokenizer can split one UTF-8 character
across two tokens; decoding the first token alone yields the replacement character U+FFFD, which the
next token then replaces, so the text already sent would have had to change. Cassette refuses to
send text it may have to take back. The fix holds back an incomplete trailing character until the
next token completes it, so every piece of text that is sent is final.

### A learning rate that diverged on other data

The learning rate of 1.0 used in every reported run was chosen on the 135M model and its 250
examples. When the command-line `train` command was tried on 25 different examples at the same
rate, training diverged: the training loss went 2.2, then 10.6, 54.7 and 60.9, and the model
answered every question with " and and and". The same 25 examples in memory gave a held-out loss
of 82.6 after training at 1.0, against 2.352 at 0.5, 2.407 at 0.3 and 2.425 at 0.2. The command's
default is therefore 0.3. The reported runs keep 1.0 so that the three models are trained
identically, and the in-memory comparison checks each of them for divergence: none diverged.

### Swap during the 1.7B work

The memory contract requires that an admitted operation cause no growth in swap. This was not
clean for 1.7B. Swap in use rose from 2.6 GB to 5.8 GB across the 1.7B preparation and the
in-memory comparison run. During Cassette's 1.7B drive run, swap in use stayed at or below 5.6 GB
and was 4.8 GB afterwards, but macOS swapped out 4,572,403 pages of 16 KiB, about 69 GiB, between
23:17 and 02:01 while the Cassette process held 8.6 GB and other applications were open. The cause
was not isolated. The paper therefore does not claim that the 1.7B run was free of memory pressure.

### A comparison that was not quite the same schedule

The first version of the in-memory comparison applied each adapter window's update before it
computed the next window's gradient. Cassette computes all four window gradients of an example
from the factors at the start of that example and applies them together. The two schedules do the
same amount of work but follow different paths. The first version ended at held-out losses of 2.41739, 2.19429
and 1.98271, which looked like a drive-versus-memory gap of 0.002 for the two smaller models and
0.023 for 1.7B. It was replaced by a version that follows Cassette's schedule, which ends at 2.41521,
2.19204 and 2.00526, the same as the drive runs; only that version is reported as the comparison.
The gap came from the comparison, not from the drive.

## Discussion

The first finding is that durability did not change the model. Cassette and mlx-lm are independent
implementations: different code, a different weight file (one read from verified pages on the
drive, the other converted locally to safetensors), and different control flow, with Cassette
committing and reloading its state after every update. They agree on the trained model to within
$1.8 \times 10^{-5}$ per example, which is the size of rounding differences between two FP32
implementations. The verification, the canonical serialisation of every adapter page and the
reload from the drive at every step therefore cost time but introduced no numerical change. The
experience of reaching that agreement is itself a finding: the first comparison disagreed by up to
0.023, and the cause was a difference in the update schedule of the comparison, not in Cassette.
A baseline is only as good as its fidelity to the method it is compared with, and the per-example
agreement test is what exposed the mismatch.

The second finding is that exact resumption is achievable and testable. A killed run resumed to
the same adapter digest as an unbroken one on all three models. This property follows from the
save order and from the update being a deterministic function of stored state, but it is easy to
lose in practice: any state that is not committed (a random generator's position, a data-loader
cursor, a learning-rate schedule, an optimiser's moment estimates) breaks it silently. Plain SGD has
no optimiser state, which made the property easier to obtain here; an optimiser with moments would
have to commit them with each update, which the design allows but the experiments did not test. The
resumed runs also illustrate a side effect of content addressing: their second halves wrote only
40,960 to 122,880 bytes, because the pages they produced had already been written by the unbroken
run, and a page with the same content is stored once.

The third finding is the cost, and its shape. The drive made training 16 to 41 times slower than
memory, but the overhead per update grew only 2.1 times while the model grew 12.6 times. The
overhead is mostly a fixed price per commit, dominated on this drive by forced flushes to a spinning
disk. That has two consequences. On this hardware, the relative cost falls as the computation per
update grows, so the design is least expensive, relatively, for the largest models it can run and
for updates that do more work (longer sequences, larger batches). And the cost is a property of the
drive more than of the method: the same flush measured directly on the drive's own volume, rather
than through the disk image used as the cartridge, took a median of 0.20 s instead of 1.44 s. A
faster medium, or a commit every few updates instead of every update, would change the ratio; the
second would trade the exact-resumption guarantee for a bounded loss of work, which is the trade
the deep-learning checkpoint literature makes [40, 43].

The fourth finding is negative and is the most important for how the claim should be read. The
title says training happens where the model sits on the drive, and every durable byte does live
there. But the weights are read from the drive into memory once per operation and held there; the
system does not compute from the drive in the sense of streaming weights during the arithmetic.
The attempt to go further, to run models larger than memory by compiling them, failed decisively.
The design therefore does not extend what a given machine can train; it changes where the training
lives and what can be proved about it. Systems that stream weights from storage for inference
[9, 11, 12] show that the larger problem is open to approximate methods; whether
it is open to exact, verified training is a question this work raises and does not answer.

Finally, the experiments say something modest about the training itself. One epoch of 250 examples
on a rank-8 adapter lowered held-out loss substantially on all three models, and the improvement
did not grow with model size. The trained models answered differently from their bases, mostly in
style: shorter, in the manner of the Dolly responses. The smallest model's answer about the
invention of calculus became shorter and wrong. Held-out cross-entropy measured how well each model
predicts responses of the kind it was trained on; it is not a measure of truthfulness, and nothing
here should be read as evidence that the trained models are more accurate.

## Limitations

The experiments cover one hardware configuration: one MacBook Air with 24 GB of memory and one
external hard disk, reached through an APFS disk image. Results on a solid-state drive, on a
different file system, on another operating system or on a machine with discrete GPU memory were
not measured, and the commit protocol depends on macOS's `F_FULLFSYNC` and on atomic rename in APFS.

All three models come from one family with one tokenizer and one chat template, and all fit in the
machine's memory in FP32. The largest is 1.7 billion parameters. Nothing is claimed for models that
do not fit in memory, for other architectures (mixture-of-experts models, multimodal models), or for
quantised weights.

The training is deliberately minimal: one adapter configuration (rank 8 on four down projections),
plain SGD with one learning rate chosen on the smallest model, one example per update, one epoch of
250 examples. The learning rate diverged on a different set of 25 examples, so it is not a safe
default, and the shipped command uses a lower one. Optimisers with state, larger batches,
gradient accumulation and multi-epoch schedules were not run, and the exact-resumption result has
been shown only for stateless SGD.

The evaluation measures held-out cross-entropy on 50 examples from the same distribution as the
training data, and records five generated answers per model for inspection. It does not measure
accuracy, helpfulness or harm, and the generated answers show that a lower loss can accompany a
wrong answer.

Each configuration was run once (with a second, interrupted run for the resumption test). The
bootstrap bound captures the variation over held-out examples, not over training seeds, data
orderings or hardware runs. The timing measurements are single runs on a machine that was also
running other applications; in particular, macOS swapped heavily during the 1.7B drive run for a
reason that was not isolated, and the timings and memory figures for 1.7B should be read with that
in mind.

The internal-disk check is a scan for large files in model formats modified during the experiments.
It would not detect a small file, data written and deleted between scans, data written to swap, or
a model stored under an unrecognised format and a misleading extension. It found no model or
training file, which is evidence for the claim but not a proof of it.

The memory admission bound is an estimate with a margin that shrinks with model size (the measured
peak was 21%, 30% and 52% of the bound for the three models). It is derived from the graph and
checked against measurement on these three models, but it is not a proof that the bound holds for
every model.

Finally, this paper is written by the system's authors, and the in-memory comparison was written
for this paper. Its fidelity was checked by requiring identical untrained losses and was improved
after a schedule mismatch was found, but it is not an independent third-party replication.

## Conclusion

Cassette shows that a language model can be trained where it sits on an external drive, with every
byte verified, and that doing so does not change the model it produces. On SmolLM models of 135
million, 360 million and 1.7 billion parameters, training on the drive lowered held-out loss by
0.570 to 0.706 nats per token, matched an independent in-memory implementation to within
$1.8 \times 10^{-5}$ per example, resumed from a kill to bit-identical adapters, and left no model or
training data on the internal disk. The price was time: 16 to 41 times slower than memory on a
spinning disk, a cost dominated by forced flushes that falls, relatively, as models grow. The
original ambition of training models larger than memory by compiling them failed and is reported
as such. What remains is a narrower and verified result: the drive can be the complete, durable and
verifiable home of a model's training life, at a cost that this paper measures.

## References

[1] Edward J. Hu, Yelong Shen, Phillip Wallis, Zeyuan Allen-Zhu, Yuanzhi Li, Shean Wang, et al.. LoRA: Low-Rank Adaptation of Large Language Models. International Conference on Learning Representations, 2022. https://arxiv.org/abs/2106.09685

[2] Apple machine learning research (ml-explore). MLX: An array framework for Apple silicon. GitHub repository ml-explore/mlx, 2023. https://github.com/ml-explore/mlx

[3] Loubna Ben Allal, Anton Lozhkov, Elie Bakouch, Gabriel Martín Blázquez, Guilherme Penedo, Lewis Tunstall, et al.. SmolLM2: When Smol Goes Big -- Data-Centric Training of a Small Language Model. arXiv preprint 2502.02737, 2025. https://arxiv.org/abs/2502.02737

[4] Ollama. Ollama. GitHub repository ollama/ollama, 2023. https://github.com/ollama/ollama

[5] Databricks. Databricks Dolly (databricks-dolly-15k). GitHub repository databrickslabs/dolly, 2023. https://github.com/databrickslabs/dolly

[6] ml-explore. mlx-lm: Run LLMs with MLX. GitHub repository ml-explore/mlx-lm, 2025. https://github.com/ml-explore/mlx-lm

[7] Sean Quinlan, Sean Dorward. Venti: A New Approach to Archival Storage. Conference on File and Storage Technologies (FAST 2002), 2002. https://www.usenix.org/legacy/events/fast02/quinlan.html

[8] Thanumalayan Sankaranarayana Pillai, Vijay Chidambaram, Ramnatthan Alagappan, Samer Al-Kiswany, Andrea C. Arpaci-Dusseau, Remzi H. Arpaci-Dusseau. All File Systems Are Not Created Equal: On the Complexity of Crafting Crash-Consistent Applications. 11th USENIX Symposium on Operating Systems Design and Implementation (OSDI 14), 2014. https://www.usenix.org/conference/osdi14/technical-sessions/presentation/pillai

[9] Ying Sheng, Lianmin Zheng, Binhang Yuan, Zhuohan Li, Max Ryabinin, Daniel Y. Fu, et al.. FlexGen: High-Throughput Generative Inference of Large Language Models with a Single GPU. International Conference on Machine Learning, 2023. https://arxiv.org/abs/2303.06865

[10] Reza Yazdani Aminabadi, Samyam Rajbhandari, Ammar Ahmad Awan, Cheng Li, Du Li, Elton Zheng, et al.. DeepSpeed-Inference: Enabling Efficient Inference of Transformer Models at Unprecedented Scale. International Conference for High Performance Computing, Networking, Storage and Analysis (SC), 2022. https://doi.org/10.1109/sc41404.2022.00051

[11] Keivan Alizadeh, Seyed Iman Mirzadeh, Dmitry Belenko, S. Khatamifard, Minsik Cho, Carlo C Del Mundo, et al.. LLM in a flash: Efficient Large Language Model Inference with Limited Memory. Annual Meeting of the Association for Computational Linguistics, 2024. https://doi.org/10.18653/v1/2024.acl-long.678

[12] Yixin Song, Zeyu Mi, Haotong Xie, Haibo Chen. PowerInfer: Fast Large Language Model Serving with a Consumer-grade GPU. ACM SIGOPS Symposium on Operating Systems Principles (SOSP), 2024. https://doi.org/10.1145/3694715.3695964

[13] Zhenliang Xue, Yixin Song, Zeyu Mi, Xinrui Zheng, Yubin Xia, Haibo Chen. PowerInfer-2: Fast Large Language Model Inference on a Smartphone. arXiv preprint 2406.06282, 2024. https://arxiv.org/abs/2406.06282

[14] Keisuke Kamahori, Tian Tang, Yile Gu, Kan Zhu, Baris Kasikci. Fiddler: CPU-GPU Orchestration for Fast Inference of Mixture-of-Experts Models. International Conference on Learning Representations, 2025. https://arxiv.org/abs/2402.07033

[15] Leyang Xue, Yao Fu, Zhan Lu, Luo Mai, Mahesh Marina. MoE-Infinity: Efficient MoE Inference on Personal Machines with Sparsity-Aware Expert Cache. arXiv preprint 2401.14361, 2024. https://arxiv.org/abs/2401.14361

[16] Rongjie Yi, Liwei Guo, Shiyun Wei, Ao Zhou, Shangguang Wang, Mengwei Xu. EdgeMoE: Empowering Sparse Large Language Models on Mobile Devices. IEEE Transactions on Mobile Computing, 2025. https://doi.org/10.1109/tmc.2025.3546466

[17] Liwei Guo, Wonkyo Choe, Felix Xiaozhu Lin. STI: Turbocharge NLP Inference at the Edge via Elastic Pipelining. International Conference on Architectural Support for Programming Languages and Operating Systems (ASPLOS), 2023. https://doi.org/10.1145/3575693.3575698

[18] Woosuk Kwon, Zhuohan Li, Siyuan Zhuang, Ying Sheng, Lianmin Zheng, Cody Hao Yu, et al.. Efficient Memory Management for Large Language Model Serving with PagedAttention. ACM SIGOPS Symposium on Operating Systems Principles (SOSP), 2023. https://doi.org/10.1145/3600006.3613165

[19] Tianqi Chen, Bing Xu, Chiyuan Zhang, Carlos Guestrin. Training Deep Nets with Sublinear Memory Cost. arXiv preprint 1604.06174, 2016. https://arxiv.org/abs/1604.06174

[20] Minsoo Rhu, Natalia Gimelshein, Jason Clemons, Arslan Zulfiqar, Stephen W. Keckler. vDNN: Virtualized deep neural networks for scalable, memory-efficient neural network design. IEEE/ACM International Symposium on Microarchitecture (MICRO), 2016. https://doi.org/10.1109/micro.2016.7783721

[21] Chien-Chin Huang, Gu Jin, Jinyang Li. SwapAdvisor: Pushing Deep Learning Beyond the GPU Memory Limit via Smart Swapping. International Conference on Architectural Support for Programming Languages and Operating Systems (ASPLOS), 2020. https://doi.org/10.1145/3373376.3378530

[22] Xuan Peng, Xuanhua Shi, Hulin Dai, Hai Jin, Weiliang Ma, Qian Xiong, et al.. Capuchin: Tensor-based GPU Memory Management for Deep Learning. International Conference on Architectural Support for Programming Languages and Operating Systems (ASPLOS), 2020. https://doi.org/10.1145/3373376.3378505

[23] Samyam Rajbhandari, Jeff Rasley, Olatunji Ruwase, Yuxiong He. ZeRO: Memory optimizations Toward Training Trillion Parameter Models. International Conference for High Performance Computing, Networking, Storage and Analysis (SC), 2020. https://doi.org/10.1109/sc41405.2020.00024

[24] Jie Ren, Samyam Rajbhandari, Reza Yazdani Aminabadi, Olatunji Ruwase, Shuangyan Yang, Minjia Zhang, et al.. ZeRO-Offload: Democratizing Billion-Scale Model Training. arXiv preprint 2101.06840, 2021. https://arxiv.org/abs/2101.06840

[25] Samyam Rajbhandari, Olatunji Ruwase, Jeff Rasley, Shaden Smith, Yuxiong He. ZeRO-Infinity: Breaking the GPU Memory Wall for Extreme Scale Deep Learning. International Conference for High Performance Computing, Networking, Storage and Analysis (SC), 2021. https://doi.org/10.1145/3458817.3476205

[26] Jonghyun Bae, Jongsung Lee, Yunho Jin, Sam Son, Shine Kim, Hakbeom Jang, et al.. FlashNeuron: SSD-Enabled Large-Batch Training of Very Deep Neural Networks. 19th USENIX Conference on File and Storage Technologies (FAST 21), 2021. https://www.usenix.org/conference/fast21/presentation/bae

[27] Hongsun Jang, Jaeyong Song, Jaewon Jung, Jaeyoung Park, Youngsok Kim, Jinho Lee. Smart-Infinity: Fast Large Language Model Training using Near-Storage Processing on a Real System. IEEE International Symposium on High-Performance Computer Architecture (HPCA), 2024. https://doi.org/10.1109/hpca57654.2024.00034

[28] Tim Dettmers, Mike Lewis, Sam Shleifer, Luke Zettlemoyer. 8-bit Optimizers via Block-wise Quantization. International Conference on Learning Representations, 2022. https://arxiv.org/abs/2110.02861

[29] Jiawei Zhao, Zhenyu Zhang, Beidi Chen, Zhangyang Wang, Anima Anandkumar, Yuandong Tian. GaLore: Memory-Efficient LLM Training by Gradient Low-Rank Projection. International Conference on Machine Learning, 2024. https://arxiv.org/abs/2403.03507

[30] Neil Houlsby, Andrei Giurgiu, Stanislaw Jastrzebski, Bruna Morrone, Quentin de Laroussilhe, Andrea Gesmundo, et al.. Parameter-Efficient Transfer Learning for NLP. International Conference on Machine Learning, 2019. https://arxiv.org/abs/1902.00751

[31] Xiang Lisa Li, Percy Liang. Prefix-Tuning: Optimizing Continuous Prompts for Generation. Proceedings of the 59th Annual Meeting of the Association for Computational Linguistics and the 11th International Joint Conference on Natural Language Processing (Volume 1: Long Papers), 2021. https://doi.org/10.18653/v1/2021.acl-long.353

[32] Brian Lester, Rami Al-Rfou, Noah Constant. The Power of Scale for Parameter-Efficient Prompt Tuning. Conference on Empirical Methods in Natural Language Processing (EMNLP), 2021. https://doi.org/10.18653/v1/2021.emnlp-main.243

[33] Armen Aghajanyan, Sonal Gupta, Luke Zettlemoyer. Intrinsic Dimensionality Explains the Effectiveness of Language Model Fine-Tuning. Proceedings of the 59th Annual Meeting of the Association for Computational Linguistics and the 11th International Joint Conference on Natural Language Processing (Volume 1: Long Papers), 2021. https://doi.org/10.18653/v1/2021.acl-long.568

[34] Qingru Zhang, Minshuo Chen, Alexander Bukharin, Nikos Karampatziakis, Pengcheng He, Yu Cheng, et al.. AdaLoRA: Adaptive Budget Allocation for Parameter-Efficient Fine-Tuning. arXiv preprint 2303.10512, 2023. https://arxiv.org/abs/2303.10512

[35] Shih-Yang Liu, Chien-Yi Wang, Hongxu Yin, Pavlo Molchanov, Yu-Chiang Frank Wang, Kwang-Ting Cheng, et al.. DoRA: Weight-Decomposed Low-Rank Adaptation. arXiv preprint 2402.09353, 2024. https://arxiv.org/abs/2402.09353

[36] Tim Dettmers, Artidoro Pagnoni, Ari Holtzman, Luke Zettlemoyer. QLoRA: Efficient Finetuning of Quantized LLMs. Advances in Neural Information Processing Systems, 2023. https://doi.org/10.52202/075280-0441

[37] Haokun Liu, Derek Tam, Mohammed Muqeeth, Jay Mohta, Tenghao Huang, Mohit Bansal, et al.. Few-Shot Parameter-Efficient Fine-Tuning is Better and Cheaper than In-Context Learning. Advances in Neural Information Processing Systems, 2022. https://doi.org/10.52202/068431-0142

[38] Dan Biderman, Jacob Portes, Jose Javier Gonzalez Ortiz, Mansheej Paul, Philip Greengard, Connor Jennings, et al.. LoRA Learns Less and Forgets Less. Transactions on Machine Learning Research, 2024. https://arxiv.org/abs/2405.09673

[39] Ying Sheng, Shiyi Cao, Dacheng Li, Coleman Hooper, Nicholas Lee, Shuo Yang, et al.. S-LoRA: Serving Thousands of Concurrent LoRA Adapters. arXiv preprint 2311.03285, 2023. https://arxiv.org/abs/2311.03285

[40] Jayashree Mohan, Amar Phanishayee, Vijay Chidambaram. CheckFreq: Frequent, Fine-Grained DNN Checkpointing. 19th USENIX Conference on File and Storage Technologies (FAST 21), 2021. https://www.usenix.org/conference/fast21/presentation/mohan

[41] Assaf Eisenman, Kiran Kumar Matam, Steven Ingram, Dheevatsa Mudigere, Raghuraman Krishnamoorthi, Krishnakumar Nair, et al.. Check-N-Run: A Checkpointing System for Training Deep Learning Recommendation Models. arXiv preprint 2010.08679, 2020. https://arxiv.org/abs/2010.08679

[42] Zhuang Wang, Zhen Jia, Shuai Zheng, Zhen Zhang, Xinwei Fu, T. S. Eugene Ng, et al.. GEMINI: Fast Failure Recovery in Distributed Training with In-Memory Checkpoints. ACM SIGOPS Symposium on Operating Systems Principles (SOSP), 2023. https://doi.org/10.1145/3600006.3613145

[43] Tanmaey Gupta, Sanjeev Krishnan, Rituraj Kumar, Abhishek Vijeev, Bhargav Gulavani, Nipun Kwatra, et al.. Just-In-Time Checkpointing: Low Cost Error Recovery from Deep Learning Training Failures. European Conference on Computer Systems, 2024. https://doi.org/10.1145/3627703.3650085

[44] Borui Wan, Mingji Han, Yiyao Sheng, Yanghua Peng, Haibin Lin, Mofan Zhang, et al.. ByteCheckpoint: A Unified Checkpointing System for Large Foundation Model Development. arXiv preprint 2407.20143, 2024. https://arxiv.org/abs/2407.20143

[45] Avinash Maurya, Robert Underwood, M. Mustafa Rafique, Franck Cappello, Bogdan Nicolae. DataStates-LLM: Lazy Asynchronous Checkpointing for Large Language Models. ACM International Symposium on High-Performance Parallel and Distributed Computing (HPDC), 2024. https://doi.org/10.1145/3625549.3658685

[46] Vijay Chidambaram, Thanumalayan Sankaranarayana Pillai, Andrea C. Arpaci-Dusseau, Remzi H. Arpaci-Dusseau. Optimistic crash consistency. ACM SIGOPS Symposium on Operating Systems Principles (SOSP), 2013. https://doi.org/10.1145/2517349.2522726

[47] C. Mohan, Don Haderle, Bruce Lindsay, Hamid Pirahesh, Peter Schwarz. ARIES: A Transaction Recovery Method Supporting Fine-Granularity Locking and Partial Rollbacks Using Write-Ahead Logging. ACM Transactions on Database Systems, 1992. https://doi.org/10.1145/128765.128770

[48] Ralph C. Merkle. A Digital Signature Based on a Conventional Encryption Function. Lecture Notes in Computer Science, 1988. https://doi.org/10.1007/3-540-48184-2_32

[49] Athicha Muthitacharoen, Benjie Chen, David Mazières. A low-bandwidth network file system. Proceedings of the eighteenth ACM symposium on Operating systems principles, 2001. https://doi.org/10.1145/502034.502052

[50] Benjamin Zhu, Kai Li, Hugo Patterson. Avoiding the Disk Bottleneck in the Data Domain Deduplication File System. 6th USENIX Conference on File and Storage Technologies (FAST 08), 2008. https://www.usenix.org/conference/fast-08/avoiding-disk-bottleneck-data-domain-deduplication-file-system

[51] David Mazières, Michael Kaminsky, M. Frans Kaashoek, Emmett Witchel. Separating key management from file system security. Proceedings of the seventeenth ACM symposium on Operating systems principles, 1999. https://doi.org/10.1145/319151.319160

[52] Kevin Fu, M. Frans Kaashoek, David Mazières. Fast and secure distributed read-only file system. ACM Transactions on Computer Systems, 2002. https://doi.org/10.1145/505452.505453

[53] Yupu Zhang, Abhishek Rajimwale, Andrea C. Arpaci-Dusseau, Remzi H. Arpaci-Dusseau. End-to-end Data Integrity for File Systems: A ZFS Case Study. 8th USENIX Conference on File and Storage Technologies (FAST 10), 2010. https://www.usenix.org/conference/fast-10/end-end-data-integrity-file-systems-zfs-case-study

[54] Juan Benet. IPFS - Content Addressed, Versioned, P2P File System. arXiv preprint 1407.3561, 2014. https://arxiv.org/abs/1407.3561

[55] Jean-Philippe Aumasson, Samuel Neves, Zooko Wilcox-O’Hearn, Christian Winnerlein. BLAKE2: Simpler, Smaller, Fast as MD5. Lecture Notes in Computer Science, 2013. https://doi.org/10.1007/978-3-642-38980-1_8

[56] H. Brendan McMahan, Eider Moore, Daniel Ramage, Seth Hampson, Blaise Agüera y Arcas. Communication-Efficient Learning of Deep Networks from Decentralized Data. International Conference on Artificial Intelligence and Statistics, 2016. https://arxiv.org/abs/1602.05629

[57] Han Cai, Chuang Gan, Ligeng Zhu, Song Han. TinyTL: Reduce Activations, Not Trainable Parameters for Efficient On-Device Learning. arXiv preprint 2007.11622, 2020. https://arxiv.org/abs/2007.11622

[58] Ji Lin, Ligeng Zhu, Wei-Ming Chen, Wei-Chen Wang, Chuang Gan, Song Han. On-Device Training Under 256KB Memory. Advances in Neural Information Processing Systems, 2022. https://doi.org/10.52202/068431-1667

[59] Shishir G. Patil, Paras Jain, Prabal Dutta, Ion Stoica, Joseph E. Gonzalez. POET: Training Neural Networks on Tiny Devices with Integrated Rematerialization and Paging. International Conference on Machine Learning, 2022. https://arxiv.org/abs/2207.07697

[60] Ligeng Zhu, Lanxiang Hu, Ji Lin, Wei-Ming Chen, Wei-Chen Wang, Chuang Gan, et al.. PockEngine: Sparse and Efficient Fine-tuning in a Pocket. IEEE/ACM International Symposium on Microarchitecture (MICRO), 2023. https://doi.org/10.1145/3613424.3614307

[61] Daliang Xu, Mengwei Xu, Qipeng Wang, Shangguang Wang, Yun Ma, Kang Huang, et al.. Mandheling: Mixed-Precision On-Device DNN Training with DSP Offloading. ACM Annual International Conference on Mobile Computing and Networking (MobiCom), 2022. https://doi.org/10.1145/3495243.3560545

[62] Sadhika Malladi, Tianyu Gao, Eshaan Nichani, Alex Damian, Jason Lee, Danqi Chen, et al.. Fine-Tuning Language Models with Just Forward Passes. Advances in Neural Information Processing Systems, 2023. https://doi.org/10.52202/075280-2308

[63] Mengwei Xu, Dongqi Cai, Yaozong Wu, Xiang Li, Shangguang Wang. FwdLLM: Efficient FedLLM using Forward Gradient. arXiv preprint 2308.13894, 2023. https://arxiv.org/abs/2308.13894

[64] Ashish Vaswani, Noam Shazeer, Niki Parmar, Jakob Uszkoreit, Llion Jones, Aidan N. Gomez, et al.. Attention Is All You Need. Advances in Neural Information Processing Systems, 2017. https://arxiv.org/abs/1706.03762

[65] Hugo Touvron, Thibaut Lavril, Gautier Izacard, Xavier Martinet, Marie-Anne Lachaux, Timothée Lacroix, et al.. LLaMA: Open and Efficient Foundation Language Models. arXiv preprint 2302.13971, 2023. https://arxiv.org/abs/2302.13971

[66] Jianlin Su, Murtadha Ahmed, Yu Lu, Shengfeng Pan, Wen Bo, Yunfeng Liu. RoFormer: Enhanced transformer with Rotary Position Embedding. Neurocomputing, 2023. https://doi.org/10.1016/j.neucom.2023.127063

[67] Noam Shazeer. GLU Variants Improve Transformer. arXiv preprint 2002.05202, 2020. https://arxiv.org/abs/2002.05202

[68] Biao Zhang, Rico Sennrich. Root Mean Square Layer Normalization. Advances in Neural Information Processing Systems, 2019. https://arxiv.org/abs/1910.07467

[69] B. Efron. Bootstrap Methods: Another Look at the Jackknife. The Annals of Statistics, 1979. https://doi.org/10.1214/aos/1176344552

[70] Philipp Koehn. Statistical Significance Tests for Machine Translation Evaluation. Proceedings of the 2004 Conference on Empirical Methods in Natural Language Processing, 2004. https://aclanthology.org/W04-3250/

[71] ggml-org. llama.cpp: LLM inference in C/C++. GitHub repository ggml-org/llama.cpp, 2023. https://github.com/ggml-org/llama.cpp
