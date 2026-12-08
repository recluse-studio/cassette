# store.py — identity, content, export, update, removal, lifecycle, and durable generations (Q1/Q6/Q25/Q26/Q32/Q49/Q53/Q54/Q57/Q60/Q62/Q73); depends on errors.py, schema.
"""Own model identity, content, cartridge lifecycle, repair, and callable generations.

Source adapters may accept mutable aliases, but they must return a canonical locator and a typed
immutable revision digest. Requested aliases remain provenance; they never enter the identity.
Cassette-owned identities and canonical content use BLAKE3 through this module alone. SafeTensors
and GGUF payloads enter bounded pages and segments; tensor maps retain their semantic byte ranges
while a separate fixed-record index owns physical placement.
"""

from __future__ import annotations

from collections.abc import Callable, Mapping
import asyncio
import copy
import ctypes
from dataclasses import dataclass, field, replace
import errno
import fcntl
from functools import partial
import hashlib
import json
import math
import os
from pathlib import Path
import platform
import plistlib
import re
import stat
import struct
import sys
import tempfile
import threading
import time
import uuid

from blake3 import blake3
import rfc8785
import resumablesha256

from errors import CassetteError
from schema.tables import EXPORT_TARGETS
from schema.validator import validate

_DIGEST_HEX_LENGTHS = {"blake3": 64, "sha256": 64, "git-sha1": 40}
_HEX = frozenset("0123456789abcdef")
_REVISION_KINDS = frozenset({"source", "executable", "tuned", "updated", "exported"})
_MAX_JSON_INTEGER = 2**53 - 1
_MAX_UNSIGNED_BYTES = 2**64 - 1
_TRANSITION_BYTE_FIELDS = (
    "payload_bytes", "journal_bytes", "index_bytes", "root_bytes", "pointer_bytes",
    "recovery_bytes",
)
_INTEGRITY_STATES = frozenset({
    "VALID", "SUSPECT", "VERIFYING", "CORRUPT", "REPAIRING", "UNAVAILABLE",
})
_INTEGRITY_TRANSITIONS = {
    "VALID": frozenset({"SUSPECT"}),
    "SUSPECT": frozenset({"VERIFYING"}),
    "VERIFYING": frozenset({"VALID", "CORRUPT"}),
    "CORRUPT": frozenset({"REPAIRING"}),
    "REPAIRING": frozenset({"VALID", "UNAVAILABLE"}),
    "UNAVAILABLE": frozenset(),
}
_CARTRIDGE_TRANSITIONS = {
    "UNMOUNTED": frozenset({"MOUNTED_UNVERIFIED"}),
    "MOUNTED_UNVERIFIED": frozenset({"MOUNTED_VERIFIED", "READ_ONLY", "DISCONNECTED", "FAILED"}),
    "MOUNTED_VERIFIED": frozenset({"ACTIVE", "UNMOUNTED", "DISCONNECTED", "SLEEPING", "REVALIDATING", "FAILED"}),
    "ACTIVE": frozenset({"QUIESCING", "DISCONNECTED", "SLEEPING", "REVALIDATING", "FAILED"}),
    "QUIESCING": frozenset({"MOUNTED_VERIFIED", "READ_ONLY", "DISCONNECTED", "SLEEPING", "REVALIDATING", "FAILED"}),
    "DISCONNECTED": frozenset({"REVALIDATING"}),
    "SLEEPING": frozenset({"REVALIDATING"}),
    "REVALIDATING": frozenset({"MOUNTED_VERIFIED", "READ_ONLY", "DISCONNECTED", "SLEEPING", "FAILED"}),
    "READ_ONLY": frozenset({"UNMOUNTED", "DISCONNECTED", "SLEEPING", "REVALIDATING", "FAILED"}),
    "FAILED": frozenset({"UNMOUNTED", "DISCONNECTED", "REVALIDATING"}),
}
_CARTRIDGE_EVENTS = {
    "disconnect": "DISCONNECTED", "sleep": "SLEEPING", "wake": "REVALIDATING",
    "bus_reset": "REVALIDATING", "port_migration": "REVALIDATING",
}
_CARTRIDGE_IDENTITY_NAME = "cartridge.json"
_DARWIN_MNT_LOCAL = 0x00001000
_DARWIN_ATTR_VOL_UUID = 0x00040000
_DRIVE_ROOT_NAME = re.compile(r"[A-Za-z0-9][A-Za-z0-9._-]{0,127}")
PAGE_BYTES = 4 * 1024 * 1024
SEGMENT_BYTES = 1024 * 1024 * 1024
# A verified source shard is adopted by clone as one segment at its published size (Q4: no full copy);
# segments Cassette itself assembles in memory keep the 1 GiB bound above.
ADOPTED_SEGMENT_BYTES = 64 * SEGMENT_BYTES
SAFETENSORS_HEADER_BYTES = 100_000_000
TRANSFER_CHUNK_BYTES = 4 * 1024 * 1024
STORAGE_PROFILER_VERSION = '7-retained-source-transfer'
_EXPORT_MANIFEST_BYTES = 100_000_000
_SAFETENSORS_DTYPE_BITS = {
    "F4": 4, "F6_E2M3": 6, "F6_E3M2": 6,
    "BOOL": 8, "U8": 8, "I8": 8, "F8_E5M2": 8, "F8_E4M3": 8, "F8_E8M0": 8,
    "I16": 16, "U16": 16, "F16": 16, "BF16": 16,
    "I32": 32, "U32": 32, "F32": 32,
    "I64": 64, "U64": 64, "F64": 64,
}
_GGUF_HEADER_BYTES = 100_000_000
_GGUF_MAX_ITEMS = 1_048_576
_GGUF_SCALARS = {
    0: "<B", 1: "<b", 2: "<H", 3: "<h", 4: "<I", 5: "<i", 6: "<f",
    7: "<?", 10: "<Q", 11: "<q", 12: "<d",
}
_GGUF_TENSOR_TYPES = {
    0: ("F32", 1, 4),
    1: ("F16", 1, 2),
    2: ("Q4_0", 32, 18),
    3: ("Q4_1", 32, 20),
    6: ("Q5_0", 32, 22),
    7: ("Q5_1", 32, 24),
    8: ("Q8_0", 32, 34),
    9: ("Q8_1", 32, 40),
    10: ("Q2_K", 256, 84),
    11: ("Q3_K", 256, 110),
    12: ("Q4_K", 256, 144),
    13: ("Q5_K", 256, 176),
    14: ("Q6_K", 256, 210),
    15: ("Q8_K", 256, 292),
    24: ("I8", 1, 1),
    25: ("I16", 1, 2),
    26: ("I32", 1, 4),
    27: ("I64", 1, 8),
    28: ("F64", 1, 8),
    30: ("BF16", 1, 2),
}
_INDEX_RECORD = struct.Struct(">32s32sQI")
_IDENTITY_RECORD_FIELDS = frozenset({
    "source_kind", "locator", "immutable_revision", "artifacts", "format_versions",
    "tensor_index_digest", "config_digest", "architecture", "operator_set",
    "tokenizer_digest", "processor_digest", "template_digest", "precision_scheme",
    "license_digest", "parent_ids", "transform_manifest_digest",
})
_ROOT_FIELDS = frozenset({
    "identity", "parents", "provenance", "semantic_assets", "tensor_maps", "operators",
    "plans", "deltas", "integrity_root",
})
_TRANSACTION_STATES = (
    "PREPARE",
    "WRITE_TEMP",
    "READBACK_HASH",
    "JOURNAL_PAGE",
    "WRITE_CANDIDATE_ROOT",
    "FULLFSYNC",
    "SWAP_GENERATION_POINTER",
    "FULLFSYNC",
    "COMMITTED",
)
_DEPENDENCY_ORDER = ("payloads", "indexes", "child_root", "verification", "generation_pointer")
_TRANSACTION_FIELDS = frozenset({
    "transaction_id", "step", "state", "candidate_generation", "candidate_root",
    "candidate_id", "expected_parent_generation", "expected_parent_id", "expected_parent_root",
    "generation_record_digest", "dependency_order", "dependency_cursor", "pointer_cursor",
    "resume",
})
_RESUME_FIELDS = frozenset({
    "operation_version", "input_digests", "random_seed", "statistics_digest",
    "page_results", "optimizer_step", "rng_state_digest", "data_cursor", "loss_scale",
})
_TRAINING_MANIFEST_FIELDS = _RESUME_FIELDS - {"page_results"}
_GENERATION_FIELDS = frozenset({
    "generation", "child_id", "root_digest", "parent_generation", "parent_id",
    "parent_root", "training_manifest", "transaction_id",
})
_TRANSACTION_ID = re.compile(r"[A-Za-z0-9][A-Za-z0-9._-]{0,127}")
_GENERATION_NAME = re.compile(r"([0-9]{20})\.json")
_LOG2PHYS = struct.Struct("=Iqq")
_F_LOG2PHYS_EXT = 65
_LIBC = ctypes.CDLL(None, use_errno=True)
_FCLONEFILEAT = getattr(_LIBC, "fclonefileat", None)
if _FCLONEFILEAT is not None:
    _FCLONEFILEAT.argtypes = (ctypes.c_int, ctypes.c_int, ctypes.c_char_p, ctypes.c_uint32)
    _FCLONEFILEAT.restype = ctypes.c_int


@dataclass(frozen=True)
class ArtifactIdentity:
    """One Q1 artifact: canonical source path, exact byte count, and authoritative digest."""

    path: str
    size: int
    digest: str


@dataclass(frozen=True)
class IdentityTuple:
    """Q1 identity material plus non-identity alias and revision-kind evidence."""

    revision_kind: str
    source_kind: str
    source_alias: str
    canonical_locator: str
    requested_revision: str | None
    immutable_revision: str | None
    artifacts: tuple[ArtifactIdentity, ...]
    format_versions: tuple[tuple[str, str], ...]
    tensor_index_digest: str
    config_digest: str
    architecture: str
    operator_set: tuple[str, ...]
    tokenizer_digest: str
    processor_digest: str
    template_digest: str
    precision_scheme: str
    license_digest: str
    parent_ids: tuple[str, ...]
    transform_manifest_digest: str | None


@dataclass(frozen=True)
class TensorSpan:
    """One Q57 tensor interval inside one content page."""

    page_digest: str
    offset: int
    length: int
    tensor_offset: int

    def record(self) -> dict:
        return {
            "page_digest": self.page_digest,
            "offset": self.offset,
            "length": self.length,
            "tensor_offset": self.tensor_offset,
        }


@dataclass(frozen=True)
class TensorMap:
    """One semantic tensor reconstructed from representation-independent page spans."""

    semantic_tensor_id: str
    shape: tuple[int, ...]
    dtype: str
    spans: tuple[TensorSpan, ...]

    def record(self) -> dict:
        return {
            "semantic_tensor_id": self.semantic_tensor_id,
            "shape": list(self.shape),
            "dtype": self.dtype,
            "codec": "raw-little-endian",
            "plane": None,
            "spans": [span.record() for span in self.spans],
        }


@dataclass(frozen=True)
class PageLocation:
    """One fixed-schema physical index record; it never enters the logical root."""

    page_digest: str
    segment_id: str
    offset: int
    length: int


@dataclass(frozen=True)
class GenerationPin:
    """One Q73 reader pin; immutable roots keep its bytes stable across later commits."""

    generation: int
    child_id: str
    root_digest: str


@dataclass(frozen=True)
class CartridgeIdentity:
    """The exact Q49 logical, physical, and callable identity verified at one mount epoch."""

    cartridge_uuid: str
    filesystem_uuid: str
    root_generation: int | None
    root_digest: str | None


@dataclass(frozen=True)
class CartridgeAccess:
    """One epoch-bound Q49 operation authority; invalidation makes it unusable before I/O."""

    operation_id: str
    epoch: int
    write: bool


@dataclass(frozen=True)
class DriveVolume:
    """One locally mounted APFS candidate identified without writing to it."""

    name: str
    volume_uuid: str
    mount_path: str
    filesystem: str
    available_bytes: int
    device: int
    mount_source: str
    read_only: bool
    observed_access: str


@dataclass(frozen=True)
class WriterContext:
    """The exact process context that will attempt the store-owned write."""

    executable: str
    pid: int
    uid: int
    gid: int
    groups: tuple[int, ...]
    launch_host: str


@dataclass(frozen=True)
class DriveSelection:
    """A volume identity and writer context retained until the next revalidation."""

    volume: DriveVolume
    writer: WriterContext


class _DarwinAttrList(ctypes.Structure):
    """The SDK-defined attrlist layout used only for ATTR_VOL_UUID."""

    _fields_ = [
        ("bitmapcount", ctypes.c_ushort),
        ("reserved", ctypes.c_uint16),
        ("commonattr", ctypes.c_uint32),
        ("volattr", ctypes.c_uint32),
        ("dirattr", ctypes.c_uint32),
        ("fileattr", ctypes.c_uint32),
        ("forkattr", ctypes.c_uint32),
    ]


class _DarwinFsid(ctypes.Structure):
    """The SDK-defined fsid_t field embedded in Darwin's statfs structure."""

    _fields_ = [("values", ctypes.c_int32 * 2)]


class _DarwinStatfs(ctypes.Structure):
    """The arm64 macOS SDK statfs layout used for mounted-volume facts."""

    _fields_ = [
        ("block_size", ctypes.c_uint32),
        ("io_size", ctypes.c_int32),
        ("blocks", ctypes.c_uint64),
        ("free_blocks", ctypes.c_uint64),
        ("available_blocks", ctypes.c_uint64),
        ("files", ctypes.c_uint64),
        ("free_files", ctypes.c_uint64),
        ("filesystem_id", _DarwinFsid),
        ("owner", ctypes.c_uint32),
        ("filesystem_type", ctypes.c_uint32),
        ("mount_flags", ctypes.c_uint32),
        ("filesystem_subtype", ctypes.c_uint32),
        ("filesystem_name", ctypes.c_char * 16),
        ("mount_path", ctypes.c_char * 1024),
        ("mount_source", ctypes.c_char * 1024),
        ("extended_mount_flags", ctypes.c_uint32),
        ("reserved", ctypes.c_uint32 * 7),
    ]


@dataclass(frozen=True)
class TransactionState:
    """The last durable Q25 transition for one resumable generation transaction."""

    transaction_id: str
    state: str
    step: int
    candidate_generation: int
    candidate_root: str
    dependency_cursor: int
    pointer_cursor: int


@dataclass(frozen=True)
class TransactionContext:
    """Bounded Q25/Q60 restart material retained by digest and exact cartridge bytes."""

    operation_version: str
    input_digests: tuple[str, ...]
    random_seed: int | None = None
    statistics: bytes | None = None
    optimizer_step: int | None = None
    rng_state: bytes | None = None
    data_cursor: int | None = None
    loss_scale: str | None = None


@dataclass(frozen=True)
class CapacityTransition:
    """One exact Q53 transition from a committed boundary to its next durable boundary."""

    operation_id: str
    boundary_id: str
    payload_bytes: int = 0
    journal_bytes: int = 0
    index_bytes: int = 0
    root_bytes: int = 0
    pointer_bytes: int = 0
    recovery_bytes: int = 0
    declared_writes: int = 1
    write_bytes: tuple[int, ...] = ()

    def __post_init__(self) -> None:
        if (not isinstance(self.operation_id, str)
                or _TRANSACTION_ID.fullmatch(self.operation_id) is None):
            _capacity_reject(
                "unidentified", "operation_id must satisfy the durable identifier grammar",
                "INVALID_REQUEST",
            )
        if not isinstance(self.boundary_id, str) or not self.boundary_id.strip():
            _capacity_reject(self.operation_id, "boundary_id must be nonempty text", "INVALID_REQUEST")
        for name in _TRANSITION_BYTE_FIELDS:
            _capacity_value(name, getattr(self, name), self.operation_id)
        if type(self.declared_writes) is not int or self.declared_writes < 1:
            _capacity_reject(
                self.operation_id, "declared_writes must be a positive integer", "INVALID_REQUEST"
            )
        if not isinstance(self.write_bytes, tuple):
            _capacity_reject(
                self.operation_id, "write_bytes must be a tuple", "INVALID_REQUEST"
            )
        if self.write_bytes:
            if (
                len(self.write_bytes) != self.declared_writes
                or any(type(value) is not int or value < 0 for value in self.write_bytes)
                or _capacity_sum(self.write_bytes, self.operation_id) != self.total_bytes
            ):
                _capacity_reject(
                    self.operation_id,
                    "write_bytes must assign every claimed byte to each declared write",
                    "INVALID_REQUEST",
                )
        elif self.declared_writes == 1:
            object.__setattr__(self, "write_bytes", (self.total_bytes,))
        else:
            _capacity_reject(
                self.operation_id,
                "multiple declared writes require an exact per-write byte assignment",
                "INVALID_REQUEST",
            )

    @property
    def total_bytes(self) -> int:
        """Return the checked byte claim for this transition alone."""

        return _capacity_sum(
            (getattr(self, name) for name in _TRANSITION_BYTE_FIELDS), self.operation_id
        )


@dataclass(frozen=True, slots=True)
class TransferExtent:
    """One store-created sparse extent whose writes remain confined to its open handle."""

    fd: int
    offset: int
    length: int
    operation_id: str
    observer: Callable[[dict], None] | None = field(default=None, repr=False, compare=False)
    observe_process_reads: bool = field(default=False, repr=False, compare=False)

    def __post_init__(self):
        if self.observer is not None and not callable(self.observer):
            _capacity_reject(self.operation_id, "extent observer must be callable", "INVALID_REQUEST")
        if type(self.observe_process_reads) is not bool or (self.observe_process_reads and self.observer is None):
            _capacity_reject(self.operation_id, "process read samples require an extent observer", "INVALID_REQUEST")


def observe_extent_io(extent: TransferExtent, kind: str, offset: int, requested_bytes: int, action):
    """Q42: observe this extent's actual I/O without replacing its result or exception."""
    if extent.observer is None:
        return action()
    read_before = (_darwin_process_usage().values[16] if extent.observe_process_reads
                   and kind in {'read', 'PARSER_READ'} else None)
    started = time.monotonic_ns()
    def emit(result, error=None):
        row = {"kind": kind, "offset": offset, "requested_bytes": requested_bytes,
               "returned_bytes": len(result) if isinstance(result, bytes) else result if type(result) is int else 0,
               "started_ns": started, "duration_ns": time.monotonic_ns() - started, "success": error is None}
        if error is not None:
            row['error_type'] = type(error).__name__
        if read_before is not None:
            delta = _darwin_process_usage().values[16] - read_before
            if delta < 0:
                _drive_reject(extent.operation_id, 'process disk-read counter regressed', 'CAPABILITY_MISMATCH')
            row.update(process_diskio_read_bytes=delta, counter_scope='PROCESS_NOT_PER_PATH')
            row.update(process_read_counter_before=read_before, process_read_counter_after=read_before + delta,
                       observer_pid=os.getpid())
        extent.observer(row)
    try:
        result = action()
    except BaseException as error:
        try:
            emit(None, error)
        except BaseException as observer_error:
            raise error from observer_error
        raise
    emit(result)
    return result


async def await_extent_io(action, *args, **kwargs):
    """Q44/Q53: join owned blocking I/O before propagating coroutine cancellation."""
    future = asyncio.get_running_loop().run_in_executor(None, partial(action, *args, **kwargs))
    cancellation = None
    while True:
        try:
            result = await asyncio.shield(future)
            break
        except asyncio.CancelledError as error:
            if future.cancelled():
                raise
            cancellation = error
    if cancellation is not None:
        raise cancellation
    return result


@dataclass(frozen=True)
class CapacityClaim:
    """One active or paused Q53 coordination claim for exactly one transition."""

    transition: CapacityTransition
    coordinator: CapacityCoordinator = field(repr=False, compare=False)
    state: str = field(default="PLANNED", init=False)
    history: tuple[str, ...] = field(default=(), init=False)
    observations: tuple[int, ...] = field(default=(), init=False)
    writes_started: int = field(default=0, init=False)
    recovery_parent: GenerationPin | None = field(default=None, init=False)
    recovery_parent_callable: bool = field(default=False, init=False)

    @property
    def active(self) -> bool:
        """Whether this transition still owns Cassette coordination bytes."""

        return self.state == "ACTIVE"


@dataclass
class _CapacityPool:
    """One process-local Q53 claim ledger shared by every path on one filesystem."""

    lock: threading.RLock = field(default_factory=threading.RLock)
    active: dict[tuple[str, str], int] = field(default_factory=dict)


_CAPACITY_POOLS_LOCK = threading.Lock()
_CAPACITY_POOLS: dict[int, _CapacityPool] = {}


class CapacityCoordinator:
    """Measure one cartridge filesystem and coordinate its exact next-transition claims."""

    __slots__ = ("_cartridge", "_device", "_issued", "_measurement_root", "_pool")

    def __init__(self, cartridge: str | Path):
        path = Path(cartridge)
        measurement_root = path
        while not measurement_root.exists() and measurement_root != measurement_root.parent:
            measurement_root = measurement_root.parent
        try:
            device = os.stat(measurement_root).st_dev
        except OSError as error:
            _capacity_reject(
                "coordinator",
                f"cartridge path is unavailable for capacity coordination: {error}",
                "CARTRIDGE_DISCONNECTED",
                "retryable",
            )
        with _CAPACITY_POOLS_LOCK:
            pool = _CAPACITY_POOLS.setdefault(device, _CapacityPool())
        self._cartridge = path
        self._device = device
        self._issued: list[CapacityClaim] = []
        self._measurement_root = measurement_root
        self._pool = pool

    @property
    def cartridge(self) -> Path:
        """Return the exact cartridge path whose filesystem this coordinator measures."""

        return self._cartridge

    def __call__(self, transition: CapacityTransition) -> CapacityClaim:
        """Claim one exact transition through this concrete store-owned coordinator."""

        return claim_next_transition(transition, coordinator=self)

    def claims(self) -> tuple[CapacityClaim, ...]:
        """Return this coordinator's ordered claim and observation record."""

        with self._pool.lock:
            return tuple(self._issued)

    def _raw_free(self, operation_id: str) -> int:
        measurement_path = (
            self._cartridge if self._cartridge.exists() else self._measurement_root
        )
        try:
            if os.stat(measurement_path).st_dev != self._device:
                _capacity_reject(
                    operation_id,
                    "cartridge filesystem identity changed during capacity coordination",
                    "CARTRIDGE_DISCONNECTED",
                    "retryable",
                )
            snapshot = os.statvfs(measurement_path)
        except CassetteError:
            raise
        except OSError as error:
            _capacity_reject(
                operation_id,
                f"capacity measurement failed: {error}",
                "CARTRIDGE_DISCONNECTED",
                "retryable",
            )
        fragment = _capacity_value("filesystem fragment bytes", snapshot.f_frsize, operation_id)
        available_fragments = _capacity_value(
            "filesystem available fragments", snapshot.f_bavail, operation_id
        )
        if fragment == 0:
            _capacity_reject(
                operation_id,
                "filesystem capacity measurement reported a zero fragment size",
                "DURABILITY_UNSUPPORTED",
            )
        if available_fragments > _MAX_UNSIGNED_BYTES // fragment:
            _capacity_reject(operation_id, "filesystem free-byte measurement overflowed")
        return available_fragments * fragment

    def _available(self, claim: CapacityClaim | None, operation_id: str) -> int:
        """Return raw free bytes minus every other live Cassette claim."""

        with self._pool.lock:
            raw_free = self._raw_free(operation_id)
            current_key = None if claim is None else _capacity_claim_key(claim.transition)
            other_claimed = _capacity_sum(
                (
                    amount
                    for key, amount in self._pool.active.items()
                    if key != current_key
                ),
                operation_id,
            )
            return max(raw_free - other_claimed, 0)

    def _activate(self, claim: CapacityClaim) -> bool:
        """Atomically admit and record this transition against all other Cassette writers."""

        transition = claim.transition
        key = _capacity_claim_key(transition)
        with self._pool.lock:
            parent, callable_parent = _capacity_boundary_marker(self._cartridge)
            object.__setattr__(claim, "recovery_parent", parent)
            object.__setattr__(claim, "recovery_parent_callable", callable_parent)
            self._issued.append(claim)
            if key in self._pool.active:
                _capacity_reject(
                    transition.operation_id,
                    f"transition {transition.boundary_id!r} already has an active claim",
                    "INVALID_REQUEST",
                )
            raw_free = self._raw_free(transition.operation_id)
            already_claimed = _capacity_sum(
                self._pool.active.values(), transition.operation_id
            )
            available = max(raw_free - already_claimed, 0)
            _record_capacity_observation(claim, available, "MEASURE")
            object.__setattr__(claim, "history", (*claim.history, "PLAN_NEXT"))
            if available < transition.total_bytes:
                object.__setattr__(claim, "state", "PAUSED_RECOVERABLE")
                object.__setattr__(claim, "history", (*claim.history, "PAUSED_RECOVERABLE"))
                return False
            self._pool.active[key] = transition.total_bytes
            object.__setattr__(claim, "state", "ACTIVE")
            object.__setattr__(claim, "history", (*claim.history, "CLAIM_NEXT"))
            return True

    def _release(self, claim: CapacityClaim) -> None:
        """Release exactly the active ledger entry owned by this claim."""

        key = _capacity_claim_key(claim.transition)
        with self._pool.lock:
            observed = self._pool.active.get(key)
            if key not in self._pool.active or observed != claim.transition.total_bytes:
                _capacity_reject(
                    claim.transition.operation_id,
                    "active claim ledger differs from the transition being released",
                    "INVALID_REQUEST",
                )
            del self._pool.active[key]

    def _recover(self, claim: CapacityClaim) -> bool:
        """Select the valid parent or committed child through store-owned recovery."""

        return _recover_capacity_boundary(self._cartridge, claim)

    def active_claims(self) -> tuple[tuple[str, str, int], ...]:
        """Return a stable inspection record of live claims on this filesystem."""

        with self._pool.lock:
            return tuple(
                (operation_id, boundary_id, amount)
                for (operation_id, boundary_id), amount in sorted(self._pool.active.items())
            )

    def owns(self, cartridge: str | Path) -> bool:
        """Return whether a path still resolves to this coordinator's filesystem."""

        path = Path(cartridge)
        while not path.exists() and path != path.parent:
            path = path.parent
        try:
            return os.stat(path).st_dev == self._device
        except OSError:
            return False

    def owns_descriptor(self, descriptor: int) -> bool:
        """Return whether an open extent belongs to this coordinated filesystem."""

        try:
            return os.fstat(descriptor).st_dev == self._device
        except OSError:
            return False


CapacityTransitionController = CapacityCoordinator


def _capacity_coordinator(
    cartridge: str | Path,
    controller: CapacityCoordinator | None,
    operation_id: str,
) -> CapacityCoordinator:
    """Bind every storage mutation to the concrete coordinator for its filesystem."""

    if controller is None:
        return CapacityCoordinator(cartridge)
    if not isinstance(controller, CapacityCoordinator) or not controller.owns(cartridge):
        _capacity_reject(
            operation_id,
            "capacity coordinator does not own this cartridge filesystem",
            "INVALID_REQUEST",
        )
    return controller


@dataclass(frozen=True)
class ReclaimableObject:
    """The complete Q53 reclaim decision record for one Cassette object."""

    object_id: str
    cassette_owned: bool
    pinned: bool
    reachable_from_retained_root: bool
    rollback_retained: bool
    retention_class: str
    active_claim_reference: bool
    active_transaction_reference: bool
    active_journal_reference: bool

    def __post_init__(self) -> None:
        if not isinstance(self.object_id, str) or not self.object_id:
            _capacity_reject("reclaim", "object_id must be nonempty text", "INVALID_REQUEST")
        for name in (
            "cassette_owned", "pinned", "reachable_from_retained_root", "rollback_retained",
            "active_claim_reference", "active_transaction_reference", "active_journal_reference",
        ):
            if type(getattr(self, name)) is not bool:
                _capacity_reject("reclaim", f"{name} must be bool", "INVALID_REQUEST")
        if self.retention_class not in {"TEMPORARY", "REPRODUCIBLE", "DURABLE", "USER_OWNED"}:
            _capacity_reject(
                "reclaim", "retention_class must be TEMPORARY, REPRODUCIBLE, DURABLE, or USER_OWNED", "INVALID_REQUEST"
            )


@dataclass(frozen=True)
class RepairSet:
    """The verified replica and parity identities declared for one immutable root."""

    root_digest: str
    manifest_digest: str
    index_digest: str
    parity_digests: tuple[str, ...]
    required_bytes: int


@dataclass(frozen=True)
class IntegrityReport:
    """One Q62 verification or repair result with every legal state transition retained."""

    root_digest: str
    states: tuple[tuple[str, str], ...]
    transitions: tuple[tuple[str, str, str], ...]
    unavailable_pages: tuple[str, ...]

    @property
    def available(self) -> bool:
        """Whether a new run may address every page in this revision."""

        return not self.unavailable_pages


class CartridgeLifecycle:
    """Own the exact Q49 state machine and issue no reusable filesystem handle."""

    def __init__(self, cartridge_uuid: str):
        self._cartridge_uuid = _normalize_uuid(cartridge_uuid, "cartridge_uuid")
        self._state = "UNMOUNTED"
        self._identity: CartridgeIdentity | None = None
        self._path: Path | None = None
        self._epoch = 0
        self._access: CartridgeAccess | None = None
        self._transitions: list[tuple[str, str]] = []

    @property
    def state(self) -> str:
        return self._state

    @property
    def identity(self) -> CartridgeIdentity | None:
        return self._identity

    @property
    def transitions(self) -> tuple[tuple[str, str], ...]:
        return tuple(self._transitions)

    def _move(self, state: str) -> None:
        if state not in _CARTRIDGE_TRANSITIONS[self._state]:
            _lifecycle_reject(
                self._cartridge_uuid,
                f"illegal cartridge lifecycle transition {self._state} -> {state}",
                "INVALID_REQUEST",
            )
        prior = self._state
        self._state = state
        self._transitions.append((prior, state))

    def _invalidate(self) -> None:
        self._epoch += 1
        self._path = None
        self._access = None

    def mount(
        self,
        cartridge: str | Path,
        filesystem_uuid: str,
        *,
        replacement: bool = False,
    ) -> CartridgeIdentity:
        """Verify one mounted volume completely before publishing its path to an operation."""

        filesystem_uuid = _normalize_uuid(filesystem_uuid, "filesystem_uuid")
        if self._state == "UNMOUNTED":
            self._invalidate()
            self._move("MOUNTED_UNVERIFIED")
        elif self._state in {"DISCONNECTED", "FAILED"}:
            self._invalidate()
            self._move("REVALIDATING")
        elif self._state != "REVALIDATING":
            _lifecycle_reject(
                self._cartridge_uuid,
                f"mount requires UNMOUNTED, DISCONNECTED, FAILED, or REVALIDATING; found {self._state}",
                "INVALID_REQUEST",
            )
        path = Path(cartridge)
        try:
            observed_uuid = _read_cartridge_uuid(path)
            if observed_uuid != self._cartridge_uuid:
                _lifecycle_reject(
                    self._cartridge_uuid,
                    f"mounted cartridge UUID is {observed_uuid}",
                    "CARTRIDGE_IDENTITY_MISMATCH",
                )
            identity, read_only = _cartridge_snapshot(path, observed_uuid, filesystem_uuid)
            prior_filesystem = self._identity.filesystem_uuid if self._identity is not None else None
            if prior_filesystem is not None and filesystem_uuid != prior_filesystem:
                prior_root = (self._identity.root_generation, self._identity.root_digest)
                replacement_root = (identity.root_generation, identity.root_digest)
                if not replacement or identity.root_digest is None or replacement_root != prior_root:
                    _lifecycle_reject(
                        self._cartridge_uuid,
                        f"filesystem UUID changed from {prior_filesystem} to {filesystem_uuid} "
                        f"with root {replacement_root!r}; expected {prior_root!r}",
                        "CARTRIDGE_IDENTITY_MISMATCH",
                    )
        except CassetteError:
            self._path = None
            self._access = None
            if self._state != "FAILED":
                self._move("FAILED")
            raise
        except OSError as error:
            self._path = None
            self._access = None
            self._move("DISCONNECTED")
            _lifecycle_reject(
                self._cartridge_uuid, f"mounted cartridge is unavailable: {error}",
                "CARTRIDGE_DISCONNECTED",
            )
        self._identity = identity
        self._path = path
        self._move("READ_ONLY" if read_only else "MOUNTED_VERIFIED")
        return identity

    def begin(self, operation_id: str, *, write: bool) -> CartridgeAccess:
        """Start one serialized operation only from a verified mount epoch."""

        if not isinstance(operation_id, str) or _TRANSACTION_ID.fullmatch(operation_id) is None:
            _lifecycle_reject(
                self._cartridge_uuid, "operation_id does not satisfy the durable identifier grammar",
                "INVALID_REQUEST",
            )
        if type(write) is not bool:
            _lifecycle_reject(self._cartridge_uuid, "write must be bool", "INVALID_REQUEST")
        if self._access is not None:
            _lifecycle_reject(
                self._cartridge_uuid, f"operation {self._access.operation_id!r} already owns access",
                "INVALID_REQUEST",
            )
        if self._state == "READ_ONLY" and write:
            _lifecycle_reject(
                self._cartridge_uuid, "mounted cartridge is read-only", "CARTRIDGE_READ_ONLY"
            )
        if self._state not in {"MOUNTED_VERIFIED", "READ_ONLY"} or self._path is None:
            _lifecycle_reject(
                self._cartridge_uuid, f"cartridge state {self._state} has no verified access",
                "CARTRIDGE_DISCONNECTED",
            )
        access = CartridgeAccess(operation_id, self._epoch, write)
        self._access = access
        if self._state == "MOUNTED_VERIFIED":
            self._move("ACTIVE")
        return access

    def resolve(self, access: CartridgeAccess) -> Path:
        """Return the current path only while this exact access remains active and verified."""

        if (not isinstance(access, CartridgeAccess) or access is not self._access
                or access.epoch != self._epoch or self._path is None
                or self._state not in {"ACTIVE", "READ_ONLY"}):
            _lifecycle_reject(
                self._cartridge_uuid, "operation access was invalidated before filesystem use",
                "CARTRIDGE_DISCONNECTED",
            )
        return self._path

    def bind(
        self,
        access: CartridgeAccess,
        *,
        write: bool | None = None,
    ) -> BoundCartridge:
        """Bind one path-like value to this exact verified access and mount epoch."""

        self.resolve(access)
        if write is not None and type(write) is not bool:
            _lifecycle_reject(
                self._cartridge_uuid, "bound access mode must be bool or None", "INVALID_REQUEST"
            )
        return BoundCartridge(self, access, access.write if write is None else write)

    def finish(self, access: CartridgeAccess) -> CartridgeIdentity:
        """Quiesce one operation and refresh the verified root before another operation starts."""

        path = self.resolve(access)
        if self._state == "READ_ONLY":
            self._access = None
            return self._identity
        self._move("QUIESCING")
        try:
            identity, read_only = _cartridge_snapshot(
                path, self._cartridge_uuid, self._identity.filesystem_uuid
            )
        except CassetteError:
            self._access = None
            self._path = None
            self._move("FAILED")
            raise
        except OSError as error:
            self._access = None
            self._path = None
            self._move("DISCONNECTED")
            _lifecycle_reject(
                self._cartridge_uuid, f"cartridge disappeared while quiescing: {error}",
                "CARTRIDGE_DISCONNECTED",
            )
        self._identity = identity
        self._access = None
        self._move("READ_ONLY" if read_only else "MOUNTED_VERIFIED")
        return identity

    def unmount(self) -> None:
        """Invalidate access before an intentional detach from a quiescent verified state."""

        if self._access is not None or self._state not in {
            "MOUNTED_VERIFIED", "READ_ONLY", "FAILED",
        }:
            _lifecycle_reject(
                self._cartridge_uuid, f"unmount requires a quiescent verified state; found {self._state}",
                "INVALID_REQUEST",
            )
        self._invalidate()
        self._move("UNMOUNTED")

    def event(self, event: str) -> None:
        """Invalidate access and enter the exact Q49 state caused by one volume event."""

        target = _CARTRIDGE_EVENTS.get(event)
        if target is None or (event == "wake" and self._state != "SLEEPING"):
            _lifecycle_reject(
                self._cartridge_uuid, f"event {event!r} is undefined from {self._state}",
                "INVALID_REQUEST",
            )
        if self._state == target:
            return
        if target not in _CARTRIDGE_TRANSITIONS[self._state]:
            _lifecycle_reject(
                self._cartridge_uuid, f"event {event!r} is undefined from {self._state}",
                "INVALID_REQUEST",
            )
        self._invalidate()
        self._move(target)


@dataclass(frozen=True, slots=True)
class BoundCartridge(os.PathLike):
    """Resolve one cartridge path only while its Q49 access token remains current."""

    lifecycle: CartridgeLifecycle
    access: CartridgeAccess
    write: bool

    def __fspath__(self) -> str:
        if self.write and not self.access.write:
            _lifecycle_reject(
                self.lifecycle._cartridge_uuid,
                "read-only access cannot resolve a write operation",
                "CARTRIDGE_READ_ONLY",
            )
        return os.fspath(self.lifecycle.resolve(self.access))


def _lifecycle_reject(cartridge_uuid: str, detail: str, code: str) -> None:
    retryable = code in {
        "CARTRIDGE_DISCONNECTED", "CARTRIDGE_READ_ONLY", "CARTRIDGE_IDENTITY_MISMATCH",
    }
    raise CassetteError(
        code=code,
        object_id=f"cartridge:{cartridge_uuid}",
        failed_invariant="Q49: removable-volume identity and verified mount epoch",
        retryability="retryable" if retryable else "terminal",
        detail=detail,
    )


def _normalize_uuid(value: object, field: str) -> str:
    object_id = value if isinstance(value, str) and value else "unidentified"
    if not isinstance(value, str) or not value or value != value.strip():
        _lifecycle_reject(str(object_id), f"{field} must be exact nonempty UUID text", "INVALID_REQUEST")
    try:
        return str(uuid.UUID(value))
    except (ValueError, AttributeError):
        _lifecycle_reject(str(object_id), f"{field} is not a UUID", "INVALID_REQUEST")


def _drive_reject(volume_uuid: str, detail: str, code: str = "CAPABILITY_MISMATCH") -> None:
    retryable = code in {"CARTRIDGE_DISCONNECTED", "CARTRIDGE_READ_ONLY"}
    raise CassetteError(
        code=code,
        object_id=f"volume:{volume_uuid}",
        failed_invariant="Q44/Q49: mounted APFS identity and writer-context revalidation",
        retryability="retryable" if retryable else "terminal",
        detail=detail,
    )


def _darwin_statfs(mount: Path) -> _DarwinStatfs:
    if platform.system() != "Darwin":
        _drive_reject(str(mount), "mounted APFS discovery requires macOS")
    result = _DarwinStatfs()
    libc = ctypes.CDLL(None, use_errno=True)
    statfs = libc.statfs
    statfs.argtypes = (ctypes.c_char_p, ctypes.POINTER(_DarwinStatfs))
    statfs.restype = ctypes.c_int
    if statfs(os.fsencode(mount), ctypes.byref(result)) != 0:
        error = ctypes.get_errno()
        raise OSError(error, os.strerror(error), mount)
    return result


def _darwin_volume_uuid(mount: Path) -> str:
    attributes = _DarwinAttrList(bitmapcount=5, volattr=_DARWIN_ATTR_VOL_UUID)
    result = (ctypes.c_ubyte * 20)()
    libc = ctypes.CDLL(None, use_errno=True)
    getattrlist = libc.getattrlist
    getattrlist.argtypes = (
        ctypes.c_char_p,
        ctypes.POINTER(_DarwinAttrList),
        ctypes.c_void_p,
        ctypes.c_size_t,
        ctypes.c_ulong,
    )
    getattrlist.restype = ctypes.c_int
    if getattrlist(os.fsencode(mount), ctypes.byref(attributes), result, len(result), 0) != 0:
        error = ctypes.get_errno()
        raise OSError(error, os.strerror(error), mount)
    return str(uuid.UUID(bytes=bytes(result[4:])))


def _cstring(value: ctypes.Array) -> str:
    return bytes(value).split(b"\0", 1)[0].decode("utf-8", "strict")


def _observed_posix_access(mount: Path, read_only: bool) -> str:
    if read_only:
        return "READ_ONLY_VOLUME"
    metadata = mount.stat()
    uid = os.geteuid()
    groups = frozenset((os.getegid(), *os.getgroups()))
    if uid == 0:
        return "POSIX_MODE_ALLOWED"
    if uid == metadata.st_uid:
        allowed = bool(metadata.st_mode & stat.S_IWUSR)
    elif metadata.st_gid in groups:
        allowed = bool(metadata.st_mode & stat.S_IWGRP)
    else:
        allowed = bool(metadata.st_mode & stat.S_IWOTH)
    return "POSIX_MODE_ALLOWED" if allowed else "POSIX_MODE_DENIED"


def writer_process_context() -> WriterContext:
    """Report the exact Python process that would issue a subsequent store write."""

    return WriterContext(
        executable=os.path.realpath(sys.executable),
        pid=os.getpid(),
        uid=os.geteuid(),
        gid=os.getegid(),
        groups=tuple(sorted(set(os.getgroups()))),
        launch_host=platform.node(),
    )


def list_external_apfs_volumes() -> tuple[DriveVolume, ...]:
    """Read locally mounted APFS volumes below /Volumes without testing or changing write access."""

    if platform.system() != "Darwin":
        _drive_reject("unavailable", "mounted APFS discovery requires macOS")
    volumes = []
    try:
        mounts = sorted(Path("/Volumes").iterdir(), key=lambda path: path.name.casefold())
    except OSError as error:
        _drive_reject("unavailable", f"could not read /Volumes: {error}")
    for mount in mounts:
        try:
            if mount.is_symlink() or not mount.is_dir():
                continue
            filesystem = _darwin_statfs(mount)
            if not filesystem.mount_flags & _DARWIN_MNT_LOCAL:
                continue
            if _cstring(filesystem.filesystem_name).casefold() != "apfs":
                continue
            snapshot = os.statvfs(mount)
            if snapshot.f_frsize <= 0 or snapshot.f_bavail < 0:
                continue
            available_bytes = snapshot.f_frsize * snapshot.f_bavail
            volume_uuid = _darwin_volume_uuid(mount)
            read_only = bool(snapshot.f_flag & os.ST_RDONLY)
            volumes.append(
                DriveVolume(
                    name=mount.name,
                    volume_uuid=volume_uuid,
                    mount_path=str(mount),
                    filesystem="apfs",
                    available_bytes=available_bytes,
                    device=mount.stat().st_dev,
                    mount_source=_cstring(filesystem.mount_source),
                    read_only=read_only,
                    observed_access=_observed_posix_access(mount, read_only),
                )
            )
        except (OSError, UnicodeError, ValueError):
            continue
    return tuple(volumes)


def select_external_apfs_volume(volume_uuid: str) -> DriveSelection:
    """Select one exact discovered volume while retaining its current writer context."""

    normalized = _normalize_uuid(volume_uuid, "volume_uuid")
    matches = tuple(
        volume for volume in list_external_apfs_volumes() if volume.volume_uuid == normalized
    )
    if len(matches) != 1:
        _drive_reject(normalized, "selected APFS volume is unavailable or ambiguous", "CARTRIDGE_DISCONNECTED")
    return DriveSelection(volume=matches[0], writer=writer_process_context())


def revalidate_external_apfs_volume(selection: DriveSelection) -> DriveSelection:
    """Require the selected mount's stable identity before the store opens or creates a root."""

    if not isinstance(selection, DriveSelection):
        _drive_reject("unidentified", "drive selection has the wrong record shape", "INVALID_REQUEST")
    current = select_external_apfs_volume(selection.volume.volume_uuid)
    expected = selection.volume
    observed = current.volume
    if (
        observed.mount_path != expected.mount_path
        or observed.device != expected.device
        or observed.mount_source != expected.mount_source
        or observed.filesystem != expected.filesystem
    ):
        _drive_reject(
            expected.volume_uuid,
            "selected APFS volume identity changed after selection; retry with the current mount",
            "CARTRIDGE_DISCONNECTED",
        )
    return current


def storage_counter_snapshot(nodes: list[dict]) -> dict:
    """Q42/Q43: select the nearest block-driver authority; never add overlapping layers."""
    if not isinstance(nodes, list) or any(not isinstance(node, dict) or type(node.get('depth')) is not int
            or node['depth'] < 0 or not isinstance(node.get('registry_id'), str)
            or not isinstance(node.get('registry_class'), str) for node in nodes):
        _drive_reject('storage-counters', 'native counter candidates have an invalid identity or depth', 'CAPABILITY_MISMATCH')
    nearest = min((node['depth'] for node in nodes), default=None)
    selected = [node for node in nodes if node['depth'] == nearest]
    chosen = selected[0] if len(selected) == 1 else None
    result = {'authority': None, 'device_read_bytes': None, 'device_write_bytes': None,
              'device_read_operations': None, 'counter_candidates': nodes}
    if chosen is not None:
        result['authority'] = {name: chosen[name] for name in ('depth', 'registry_id', 'registry_class')}
        for target, field in (('device_read_bytes', 'read_bytes'), ('device_write_bytes', 'write_bytes'),
                              ('device_read_operations', 'read_operations')):
            value = chosen.get(field)
            result[target] = value if type(value) is int and value >= 0 else None
    return result


def drive_path_observation(selection: DriveSelection) -> dict:
    """Q43/Q49: capture the mounted device's native parent chain and physical write counter."""
    selection = revalidate_external_apfs_volume(selection)
    io = ctypes.CDLL('/System/Library/Frameworks/IOKit.framework/IOKit')
    cf = ctypes.CDLL('/System/Library/Frameworks/CoreFoundation.framework/CoreFoundation')
    signatures = {
        'IOBSDNameMatching': ([ctypes.c_uint, ctypes.c_uint, ctypes.c_char_p], ctypes.c_void_p),
        'IOServiceGetMatchingService': ([ctypes.c_uint, ctypes.c_void_p], ctypes.c_uint),
        'IORegistryEntryCreateCFProperties': ([ctypes.c_uint, ctypes.POINTER(ctypes.c_void_p), ctypes.c_void_p, ctypes.c_uint], ctypes.c_int),
        'IORegistryEntryGetParentEntry': ([ctypes.c_uint, ctypes.c_char_p, ctypes.POINTER(ctypes.c_uint)], ctypes.c_int),
        'IORegistryEntryGetRegistryEntryID': ([ctypes.c_uint, ctypes.POINTER(ctypes.c_uint64)], ctypes.c_int),
        'IOObjectGetClass': ([ctypes.c_uint, ctypes.c_void_p], ctypes.c_int),
        'IOObjectConformsTo': ([ctypes.c_uint, ctypes.c_char_p], ctypes.c_uint),
        'IOObjectRelease': ([ctypes.c_uint], ctypes.c_int),
    }
    for name, (arguments, result) in signatures.items():
        function = getattr(io, name)
        function.argtypes, function.restype = arguments, result
    cf.CFPropertyListCreateData.argtypes = [ctypes.c_void_p, ctypes.c_void_p, ctypes.c_long, ctypes.c_ulong, ctypes.c_void_p]
    cf.CFPropertyListCreateData.restype = ctypes.c_void_p
    cf.CFDataGetLength.argtypes, cf.CFDataGetLength.restype = [ctypes.c_void_p], ctypes.c_long
    cf.CFDataGetBytePtr.argtypes, cf.CFDataGetBytePtr.restype = [ctypes.c_void_p], ctypes.c_void_p
    cf.CFRelease.argtypes = [ctypes.c_void_p]
    cf.CFRelease.restype = None
    matching = io.IOBSDNameMatching(0, 0, Path(selection.volume.mount_source).name.encode())
    entry = io.IOServiceGetMatchingService(0, matching) if matching else 0
    if not entry:
        _drive_reject(selection.volume.volume_uuid, 'mounted device has no native registry identity')
    chain, counters = [], []
    try:
        while entry:
            properties, identifier = ctypes.c_void_p(), ctypes.c_uint64()
            if (io.IORegistryEntryCreateCFProperties(entry, ctypes.byref(properties), None, 0)
                    or io.IORegistryEntryGetRegistryEntryID(entry, ctypes.byref(identifier))):
                _drive_reject(selection.volume.volume_uuid, 'native device property capture failed')
            serialized = None
            try:
                serialized = cf.CFPropertyListCreateData(None, properties, 200, 0, None)
                length = cf.CFDataGetLength(serialized) if serialized else 0
                if not 0 < length <= 4 * 1024 * 1024:
                    _drive_reject(selection.volume.volume_uuid, 'native device properties exceed their bounded capture')
                values = plistlib.loads(ctypes.string_at(cf.CFDataGetBytePtr(serialized), length))
            finally:
                if serialized:
                    cf.CFRelease(serialized)
                cf.CFRelease(properties)
            fields = ('BSD Name', 'UUID', 'Content', 'Whole', 'Size', 'Preferred Block Size',
                      'Physical Block Size', 'Device Characteristics', 'Protocol Characteristics',
                      'USB Product Name', 'USB Serial Number', 'locationID', 'idVendor', 'idProduct',
                      'bcdDevice', 'PortNum', 'IOClass', 'IOProviderClass', 'APFSEncrypted', 'Encrypted',
                      'IOPlatformUUID')
            descriptors = {key: plistlib.dumps({'value': values[key]}, fmt=plistlib.FMT_BINARY).hex()
                           for key in fields if key in values}
            class_name = ctypes.create_string_buffer(128)
            if io.IOObjectGetClass(entry, class_name):
                _drive_reject(selection.volume.volume_uuid, 'native registry class capture failed')
            registry_class = class_name.value.decode('ascii')
            chain.append({'registry_id': str(identifier.value), 'registry_class': registry_class,
                          'descriptors': descriptors})
            statistics = values.get('Statistics', {})
            if io.IOObjectConformsTo(entry, b'IOBlockStorageDriver'):
                counters.append({'depth': len(chain) - 1, 'registry_id': str(identifier.value),
                    'registry_class': registry_class, 'read_bytes': statistics.get('Bytes (Read)'),
                    'write_bytes': statistics.get('Bytes (Write)'), 'read_operations': statistics.get('Operations (Read)')})
            parent = ctypes.c_uint()
            status = io.IORegistryEntryGetParentEntry(entry, b'IOService', ctypes.byref(parent))
            io.IOObjectRelease(entry)
            entry = 0 if status else parent.value
    finally:
        if entry:
            io.IOObjectRelease(entry)
    snapshot = storage_counter_snapshot(counters)
    authority = snapshot.pop('authority')
    return {'path': {'volume_uuid': selection.volume.volume_uuid, 'mount_path': selection.volume.mount_path,
                     'mount_source': selection.volume.mount_source, 'device': selection.volume.device,
                     'filesystem': selection.volume.filesystem, 'chain': chain,
                     'host': {'name': platform.node(), 'os': platform.platform()},
                     'counter_authority': authority}, **snapshot}


class _DarwinUsage(ctypes.Structure):
    """Public sys/resource.h rusage_info_v2 ABI, shared by all process I/O observations."""
    _fields_ = [('uuid', ctypes.c_uint8 * 16), ('values', ctypes.c_uint64 * 18)]


def _darwin_process_usage():
    try:
        proc = ctypes.CDLL('/usr/lib/libproc.dylib', use_errno=True)
        proc.proc_pid_rusage.argtypes = [ctypes.c_int, ctypes.c_int, ctypes.c_void_p]
        proc.proc_pid_rusage.restype = ctypes.c_int
        usage = _DarwinUsage()
        if proc.proc_pid_rusage(os.getpid(), 2, ctypes.byref(usage)):
            raise OSError(ctypes.get_errno(), 'proc_pid_rusage failed')
        return usage
    except (OSError, AttributeError) as error:
        _drive_reject('storage-process-observation', f'native process I/O telemetry is unavailable: {error}', 'CAPABILITY_MISMATCH')


def storage_host_observation() -> dict:
    """Q42/Q47: sample public macOS process counters, physical memory and thermal state."""
    usage = _darwin_process_usage()
    try:
        foundation = ctypes.CDLL('/System/Library/Frameworks/Foundation.framework/Foundation')
        objc = ctypes.CDLL('/usr/lib/libobjc.A.dylib')
        objc.objc_getClass.argtypes, objc.objc_getClass.restype = [ctypes.c_char_p], ctypes.c_void_p
        objc.sel_registerName.argtypes, objc.sel_registerName.restype = [ctypes.c_char_p], ctypes.c_void_p
        address = ctypes.cast(objc.objc_msgSend, ctypes.c_void_p).value
        send_object = ctypes.CFUNCTYPE(ctypes.c_void_p, ctypes.c_void_p, ctypes.c_void_p)(address)
        send_integer = ctypes.CFUNCTYPE(ctypes.c_uint64, ctypes.c_void_p, ctypes.c_void_p)(address)
        info = send_object(objc.objc_getClass(b'NSProcessInfo'), objc.sel_registerName(b'processInfo'))
        if not info:
            raise OSError('NSProcessInfo is unavailable')
        memory = send_integer(info, objc.sel_registerName(b'physicalMemory'))
        thermal = send_integer(info, objc.sel_registerName(b'thermalState'))
        if not memory or thermal not in range(4):
            raise OSError('native memory or thermal sample is invalid')
        return {'time_ns': time.monotonic_ns(), 'pid': os.getpid(), 'host_memory_bytes': memory, 'thermal_state': thermal,
                'rss_bytes': usage.values[6], 'physical_footprint_bytes': usage.values[7],
                'process_diskio_read_bytes': usage.values[16], 'process_diskio_written_bytes': usage.values[17]}
    except (OSError, AttributeError) as error:
        _drive_reject('storage-host-observation', f'native storage telemetry is unavailable: {error}', 'CAPABILITY_MISMATCH')


def _inventory_reject(object_id: object, detail: str) -> None:
    raise CassetteError(
        "PROVENANCE_VIOLATION",
        str(object_id),
        "Q80: exact campaign evidence",
        "terminal",
        detail,
    )


def _inventory_entries(path, excluded=()):
    """Q41: obtain the same name, type and logical data length with bounded native buffers."""
    if sys.platform != 'darwin':
        with os.scandir(path) as entries:
            return [(entry.name, stat.S_IFMT(value.st_mode), value.st_size)
                    for entry in entries if entry.name not in excluded
                    for value in (entry.stat(follow_symlinks=False),)]
    # attr.h: returned attributes, per-entry errno, name reference, vnode type, data length.
    attributes = ctypes.create_string_buffer(struct.pack('=HHIIIII', 5, 0, 0xA0000009, 0, 0, 0x200, 0))
    buffer = ctypes.create_string_buffer(65536)
    native = getattr(_LIBC, 'getattrlistbulk', None)
    if native is None:
        _inventory_reject('protected-inventory', 'native directory metadata primitive is unavailable')
    native.argtypes = (ctypes.c_int, ctypes.c_void_p, ctypes.c_void_p, ctypes.c_size_t, ctypes.c_uint64)
    native.restype = ctypes.c_int
    descriptor = None
    result = []
    try:
        descriptor = os.open(path, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
        while True:
            count = native(descriptor, attributes, buffer, len(buffer), 8)  # FSOPT_PACK_INVAL_ATTRS
            if count < 0:
                raise OSError(ctypes.get_errno(), 'native directory metadata failed', str(path))
            if count == 0:
                return result
            offset = 0
            for _ in range(count):
                if offset > len(buffer) - 40:
                    _inventory_reject('protected-inventory', 'native directory metadata exceeds its bounded buffer')
                length, common, _, _, files, _, error, relative, name_bytes, kind = struct.unpack_from(
                    '=I5IIiII', buffer, offset)
                start = offset + 28 + relative
                if (length < 40 or offset + length > len(buffer) or not common & 1
                        or start < offset + 40 or name_bytes < 2 or start + name_bytes > offset + length):
                    _inventory_reject('protected-inventory', 'native directory name attributes are incomplete or invalid')
                name = ctypes.string_at(ctypes.addressof(buffer) + start, name_bytes)
                if name[-1:] != b'\0' or b'\0' in name[:-1] or b'/' in name:
                    _inventory_reject('protected-inventory', 'native directory name is malformed')
                decoded = os.fsdecode(name[:-1])
                if name not in (b'.\0', b'..\0') and decoded not in excluded:
                    if error:
                        raise OSError(error, 'native directory entry metadata failed', str(Path(path) / decoded))
                    # Darwin omits file-only fields for directories, even with PACK_INVAL_ATTRS.
                    if kind == 1 and start < offset + 48:
                        _inventory_reject('protected-inventory', 'native regular-file data length is absent')
                    size = struct.unpack_from('=q', buffer, offset + 40)[0] if kind == 1 else 0
                    if not common & 8 or not 1 <= kind <= 10 or kind == 1 and (not files & 0x200 or size < 0):
                        _inventory_reject('protected-inventory', f'native directory attributes are incomplete or invalid; errno {error}')
                    result.append((decoded, {1: stat.S_IFREG, 2: stat.S_IFDIR,
                                   5: stat.S_IFLNK}.get(kind, 0), size if kind == 1 else 0))
                offset += length
    finally:
        if descriptor is not None:
            os.close(descriptor)


def inventory_step(root, *, excluded=(), checkpoint=None, limit=1000):
    """Q41/Q79: resumable logical-byte inventory; the result exposes only top-level names."""

    root = Path(root).resolve(strict=True)
    excluded = tuple(excluded)
    if (
        type(limit) is not int
        or limit <= 0
        or any(
            not isinstance(name, str)
            or not name
            or name.startswith("/")
            or any(part in {"", ".", ".."} for part in name.split("/"))
            for name in excluded
        )
    ):
        _inventory_reject(root, "inventory bound or volatile-entry declaration is invalid")
    entries = sorted(_inventory_entries(root, excluded=tuple(name for name in excluded if '/' not in name)))
    top = {name: 'directory' if kind == stat.S_IFDIR else 'file' if kind == stat.S_IFREG else
           'link' if kind == stat.S_IFLNK else 'special' for name, kind, _ in entries}
    if checkpoint is None:
        state = {"root": str(root), "device": str(root.stat().st_dev), "excluded": sorted(excluded),
                 "top": top, "pending": [(name, name, kind, size) for name, kind, size in reversed(entries)],
                 "bytes": dict.fromkeys(top, 0), "visited": 0}
    else:
        state = {**checkpoint, 'pending': list(checkpoint['pending']), 'bytes': dict(checkpoint['bytes']),
                 'top': dict(checkpoint['top']), 'excluded': list(checkpoint['excluded'])}
        if (state["root"] != str(root) or state["device"] != str(root.stat().st_dev)
                or state["excluded"] != sorted(excluded) or state["top"] != top):
            _inventory_reject(root, "inventory identity or top-level entries changed during traversal")
    for _ in range(limit):
        if not state["pending"]:
            break
        pending = state["pending"].pop()
        relative, owner = pending[:2]
        path = root / relative
        if Path(relative).is_absolute() or '..' in Path(relative).parts:
            _inventory_reject(root, "inventory checkpoint escapes its root")
        if any(relative == name or relative.startswith(name + "/") for name in excluded):
            continue
        if len(pending) == 2:  # Retain existing in-process checkpoint compatibility.
            metadata = path.lstat()
            kind, size = stat.S_IFMT(metadata.st_mode), metadata.st_size
        else:
            kind, size = pending[2:]
        if kind == stat.S_IFDIR:
            omitted = tuple(Path(name).name for name in excluded if Path(name).parent == Path(relative))
            state['pending'].extend(((Path(relative) / name).as_posix(), owner, child_kind, child_size)
                for name, child_kind, child_size in sorted(_inventory_entries(path, excluded=omitted), reverse=True))
        elif kind == stat.S_IFREG:
            state["bytes"][owner] += size
        state["visited"] += 1
    result = None if state["pending"] else {name: {"type": kind, "logical_bytes": state["bytes"][name]}
                                           for name, kind in top.items()}
    return {"checkpoint": state, "inventory": result, "status": "NOT_RUN" if result is None else "PASS"}


def compare_inventory(before, after):
    """Reject an inventory change outside the declared Cassette root."""

    if before != after:
        _inventory_reject("protected-inventory", "protected top-level names, types or logical byte totals changed")


def _capacity_reject(
    operation_id: str,
    detail: str,
    code: str = "CAPACITY_EXCEEDED",
    retryability: str = "terminal",
) -> None:
    raise CassetteError(
        code=code,
        object_id=f"operation:{operation_id}",
        failed_invariant="Q53: exact next-transition claim before transfer or mutation",
        retryability=retryability,
        detail=detail,
    )


def _capacity_value(field: str, value: object, operation_id: str) -> int:
    if type(value) is not int or not 0 <= value <= _MAX_UNSIGNED_BYTES:
        _capacity_reject(
            operation_id, f"{field} must be an unsigned 64-bit byte count", "INVALID_REQUEST"
        )
    return value


def _capacity_sum(values, operation_id: str) -> int:
    total = 0
    for value in values:
        value = _capacity_value("transition byte field", value, operation_id)
        if value > _MAX_UNSIGNED_BYTES - total:
            _capacity_reject(operation_id, "capacity arithmetic exceeds unsigned 64-bit bytes")
        total += value
    return total


def _capacity_claim_key(transition: CapacityTransition) -> tuple[str, str]:
    """Return the single ledger key for one operation boundary."""

    return transition.operation_id, transition.boundary_id


def _record_capacity_observation(
    claim: CapacityClaim, available: int, state: str
) -> int:
    """Append one checked available-byte observation to a claim."""

    available = _capacity_value(
        "allocatable bytes", available, claim.transition.operation_id
    )
    object.__setattr__(claim, "observations", (*claim.observations, available))
    object.__setattr__(claim, "history", (*claim.history, state))
    return available


def _observe_capacity(claim: CapacityClaim, state: str) -> int:
    """Measure physical free bytes; claims coordinate Cassette writers but do not reserve the filesystem."""

    if not isinstance(claim.coordinator, CapacityCoordinator):
        _capacity_reject(
            claim.transition.operation_id,
            "claim lacks the concrete store-owned capacity coordinator",
            "INVALID_REQUEST",
        )
    return _record_capacity_observation(
        claim,
        claim.coordinator._available(claim, claim.transition.operation_id),
        state,
    )


def _release_claim_bytes(claim: CapacityClaim) -> None:
    """Release only this transition's Cassette coordination claim."""

    claim.coordinator._release(claim)


def _pause_claim(claim: CapacityClaim, reason: str) -> CapacityClaim:
    """Recover exactly the prior or committed-child boundary, then pause this transition."""

    if claim.state == "PAUSED_RECOVERABLE":
        return claim
    if claim.state != "ACTIVE":
        _capacity_reject(
            claim.transition.operation_id, "only an active claim can pause", "INVALID_REQUEST"
        )
    recovered = claim.coordinator._recover(claim)
    if recovered is not True:
        _capacity_reject(
            claim.transition.operation_id, "boundary recovery did not select parent or committed child", "ROOT_INVALID"
        )
    _release_claim_bytes(claim)
    object.__setattr__(claim, "state", "PAUSED_RECOVERABLE")
    object.__setattr__(claim, "history", (*claim.history, "PAUSED_RECOVERABLE"))
    return claim


def claim_next_transition(
    transition: CapacityTransition,
    *,
    coordinator: CapacityCoordinator,
) -> CapacityClaim:
    """Measure, atomically coordinate, and remeasure one exact next Q53 transition."""

    if not isinstance(transition, CapacityTransition):
        _capacity_reject("unidentified", "transition must be CapacityTransition", "INVALID_REQUEST")
    if not isinstance(coordinator, CapacityCoordinator):
        _capacity_reject(
            transition.operation_id,
            "the concrete store-owned CapacityCoordinator is required",
            "INVALID_REQUEST",
        )
    claim = CapacityClaim(transition, coordinator)
    if not coordinator._activate(claim):
        return claim
    if _observe_capacity(claim, "MEASURE") < transition.total_bytes:
        return _pause_claim(claim, "post-claim capacity loss")
    return claim


def observe_claim_before_write(claim: CapacityClaim) -> CapacityClaim:
    """Remeasure immediately before one declared write or pause at its committed boundary."""

    active = _active_claim(claim, claim.transition.operation_id)
    if active.writes_started >= active.transition.declared_writes:
        _capacity_reject(
            active.transition.operation_id, "write exceeds the declared next transition", "INVALID_REQUEST"
        )
    remaining_bytes = _capacity_sum(
        active.transition.write_bytes[active.writes_started:],
        active.transition.operation_id,
    )
    if _observe_capacity(active, "MEASURE") < remaining_bytes:
        _pause_claim(active, "pre-write capacity loss")
        _capacity_reject(
            active.transition.operation_id,
            f"capacity fell below the remaining {remaining_bytes}-byte transition before write",
            retryability="retryable",
        )
    object.__setattr__(active, "writes_started", active.writes_started + 1)
    object.__setattr__(active, "history", (*active.history, "EXECUTE"))
    return active


def execute_claimed_write(claim: CapacityClaim, write: Callable[[], object]) -> object:
    """Execute one observed write and turn ENOSPC into a recoverable same-boundary pause."""

    if not callable(write):
        _capacity_reject(claim.transition.operation_id, "write must be callable", "INVALID_REQUEST")
    observe_claim_before_write(claim)
    try:
        return write()
    except OSError as error:
        if error.errno != errno.ENOSPC:
            raise
        _pause_claim(claim, "ENOSPC during declared write")
        _capacity_reject(
            claim.transition.operation_id, "ENOSPC during declared write", retryability="retryable"
        )


def _run_claimed_transition(claim: CapacityClaim, mutation: Callable[[], object]) -> object:
    """Execute one store mutation under its claim and close it only after its durable boundary."""

    if isinstance(claim, CapacityClaim) and claim.state == "PAUSED_RECOVERABLE":
        _capacity_reject(
            claim.transition.operation_id,
            f"next transition {claim.transition.boundary_id!r} has no active capacity claim",
            retryability="retryable",
        )
    try:
        result = execute_claimed_write(claim, mutation)
    except Exception:
        if isinstance(claim, CapacityClaim) and claim.active:
            _pause_claim(claim, "store mutation did not reach its durable boundary")
        raise
    complete_capacity_claim(claim)
    return result


def _run_claimed_writes(
    controller: CapacityCoordinator,
    transition: CapacityTransition,
    mutation: Callable[[CapacityClaim], object],
) -> object:
    """Run each declared physical write, then release only at the durable boundary."""

    claim = controller(transition)
    if not claim.active:
        _capacity_reject(
            transition.operation_id,
            f"next transition {transition.boundary_id!r} needs {transition.total_bytes} available bytes",
            retryability="retryable",
        )
    try:
        result = mutation(claim)
    except Exception as error:
        if claim.active:
            _pause_claim(claim, "store mutation did not reach its durable boundary")
        if isinstance(error, OSError) and error.errno == errno.ENOSPC:
            _capacity_reject(
                transition.operation_id,
                "ENOSPC before the declared durable boundary",
                retryability="retryable",
            )
        raise
    complete_capacity_claim(claim)
    return result


def _claimed_store_write(
    controller: CapacityTransitionController,
    operation_id: str,
    boundary_id: str,
    *,
    payload_bytes: int = 0,
    journal_bytes: int = 0,
    index_bytes: int = 0,
    root_bytes: int = 0,
    pointer_bytes: int = 0,
    recovery_bytes: int = 0,
    write: Callable[[], object],
) -> object:
    """Claim and complete one store-owned durable write boundary."""

    if not isinstance(controller, CapacityCoordinator):
        _capacity_reject(
            operation_id,
            "the concrete store-owned CapacityCoordinator is required",
            "INVALID_REQUEST",
        )
    transition = CapacityTransition(
        operation_id=operation_id,
        boundary_id=boundary_id,
        payload_bytes=payload_bytes,
        journal_bytes=journal_bytes,
        index_bytes=index_bytes,
        root_bytes=root_bytes,
        pointer_bytes=pointer_bytes,
        recovery_bytes=recovery_bytes,
    )
    return _run_claimed_writes(
        controller,
        transition,
        lambda claim: execute_claimed_write(claim, write),
    )


def _claimed_directories(
    controller: CapacityCoordinator,
    operation_id: str,
    boundary_id: str,
    path: Path,
    object_id: str,
) -> None:
    """Create each missing directory as its own observed zero-payload mutation."""

    missing = _missing_directories(path)
    if not missing:
        return
    transition = CapacityTransition(
        operation_id,
        boundary_id,
        declared_writes=len(missing),
        write_bytes=(0,) * len(missing),
    )

    def create(claim: CapacityClaim) -> None:
        for directory in missing:
            execute_claimed_write(claim, directory.mkdir)
            _sync_directory(directory.parent, object_id)

    _run_claimed_writes(controller, transition, create)


def complete_capacity_claim(claim: CapacityClaim) -> CapacityClaim:
    """Observe after the durable boundary, then release exactly this coordination claim."""

    active = _active_claim(claim, claim.transition.operation_id)
    if active.writes_started != active.transition.declared_writes:
        _capacity_reject(
            active.transition.operation_id, "durable boundary has undeclared writes remaining", "INVALID_REQUEST"
        )
    object.__setattr__(active, "history", (*active.history, "DURABLE_BOUNDARY"))
    try:
        _observe_capacity(active, "OBSERVE")
    finally:
        _release_claim_bytes(active)
        object.__setattr__(active, "state", "COMPLETED")
    return active


def pause_capacity_claim(claim: CapacityClaim, reason: str) -> CapacityClaim:
    """Pause an active transition only after exact same-boundary recovery."""

    if not isinstance(reason, str) or not reason:
        _capacity_reject(claim.transition.operation_id, "pause reason must be nonempty text", "INVALID_REQUEST")
    return _pause_claim(_active_claim(claim, claim.transition.operation_id), reason)


def resume_capacity_claim(
    paused_claim: CapacityClaim,
) -> CapacityClaim:
    """Retry only the paused operation's exact same transition and boundary."""

    if not isinstance(paused_claim, CapacityClaim) or paused_claim.state != "PAUSED_RECOVERABLE":
        _capacity_reject("resume", "a paused CapacityClaim is required", "INVALID_REQUEST")
    resumed = claim_next_transition(
        paused_claim.transition,
        coordinator=paused_claim.coordinator,
    )
    object.__setattr__(resumed, "history", (*paused_claim.history, "RESUME", *resumed.history))
    return resumed


def grant_transfer_extent(
    cartridge: str | Path,
    operation_id: str,
    extent_id: str,
    length: int,
    *,
    capacity_controller: CapacityCoordinator | None = None,
    require_existing: bool = False,
) -> TransferExtent:
    """Grant one sparse extent; saved-evidence verification requires the existing extent."""

    if (
        not isinstance(operation_id, str)
        or _TRANSACTION_ID.fullmatch(operation_id) is None
        or not isinstance(extent_id, str)
        or _TRANSACTION_ID.fullmatch(extent_id) is None
        or type(length) is not int
        or not 0 <= length <= 2**63 - 1
        or type(require_existing) is not bool
    ):
        _capacity_reject(
            str(operation_id),
            "transfer extent requires valid IDs, a signed 64-bit length and boolean require_existing",
            "INVALID_REQUEST",
        )
    cartridge = Path(cartridge)
    capacity_controller = _capacity_coordinator(
        cartridge, capacity_controller, operation_id
    )
    directories = []
    descriptor = None
    try:
        directories.append(os.open(cartridge, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW))
        for name in ("transfers", operation_id):
            parent_fd = directories[-1]
            try:
                directory_fd = os.open(name, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW, dir_fd=parent_fd)
            except FileNotFoundError:
                if require_existing:
                    _capacity_reject(operation_id, f"saved transfer directory {name!r} is missing", "IDENTITY_MISMATCH")
                def create_directory(claim: CapacityClaim) -> None:
                    execute_claimed_write(claim, lambda: os.mkdir(name, mode=0o700, dir_fd=parent_fd))
                    os.fsync(parent_fd)

                _run_claimed_writes(capacity_controller, CapacityTransition(
                    operation_id, f"transfer-directory:{name}", declared_writes=1, write_bytes=(0,),
                ), create_directory)
                directory_fd = os.open(name, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW, dir_fd=parent_fd)
            directories.append(directory_fd)
        directory_fd = directories[-1]
        filename = f"{extent_id}.extent"
        flags = os.O_RDWR | os.O_NOFOLLOW | os.O_NONBLOCK
        try:
            descriptor = os.open(filename, flags, dir_fd=directory_fd)
        except FileNotFoundError:
            if require_existing:
                _capacity_reject(operation_id, f"saved transfer extent {extent_id!r} is missing", "IDENTITY_MISMATCH")
            def create(claim: CapacityClaim) -> int:
                created = execute_claimed_write(claim, lambda: os.open(
                    filename, flags | os.O_CREAT | os.O_EXCL, 0o600, dir_fd=directory_fd,
                ))
                try:
                    def size_and_sync() -> None:
                        os.ftruncate(created, length)
                        os.fsync(created)
                        command = getattr(fcntl, "F_FULLFSYNC", None)
                        if command is not None:
                            fcntl.fcntl(created, command)

                    execute_claimed_write(claim, size_and_sync)
                    os.fsync(directory_fd)
                    return created
                except Exception:
                    os.close(created)
                    os.unlink(filename, dir_fd=directory_fd)
                    raise

            descriptor = _run_claimed_writes(capacity_controller, CapacityTransition(
                operation_id, f"transfer-extent:{extent_id}", declared_writes=2, write_bytes=(0, 0),
            ), create)
        metadata = os.fstat(descriptor)
        if not stat.S_ISREG(metadata.st_mode) or metadata.st_nlink != 1:
            _capacity_reject(operation_id, "transfer extent must be one owned regular file", "CONTAINMENT_REJECTED")
        if metadata.st_size != length:
            _capacity_reject(operation_id, f"existing transfer extent {extent_id!r} has another shape",
                             "IDENTITY_MISMATCH" if require_existing else "INVALID_REQUEST")
        extent = TransferExtent(descriptor, 0, length, operation_id)
        descriptor = None
        return extent
    except OSError as error:
        _capacity_reject(
            operation_id,
            f"transfer extent {extent_id!r} could not be opened within its cartridge: {error}",
            "CONTAINMENT_REJECTED" if error.errno in {errno.ELOOP, errno.ENOTDIR} else "CARTRIDGE_DISCONNECTED",
        )
    finally:
        if descriptor is not None:
            os.close(descriptor)
        for directory_fd in reversed(directories):
            os.close(directory_fd)


def _active_claim(claim: CapacityClaim, operation_id: str) -> CapacityClaim:
    if (not isinstance(claim, CapacityClaim) or not claim.active
            or claim.transition.operation_id != operation_id):
        _capacity_reject(operation_id, "an active claim for this operation is required", "INVALID_REQUEST")
    return claim


def is_reclaimable_object(candidate: ReclaimableObject) -> bool:
    """Return true only for the narrow Q53 deletion set."""

    if not isinstance(candidate, ReclaimableObject):
        _capacity_reject("reclaim", "candidate must be ReclaimableObject", "INVALID_REQUEST")
    return (
        candidate.cassette_owned
        and not candidate.pinned
        and not candidate.reachable_from_retained_root
        and not candidate.rollback_retained
        and candidate.retention_class in {"TEMPORARY", "REPRODUCIBLE"}
        and not candidate.active_claim_reference
        and not candidate.active_transaction_reference
        and not candidate.active_journal_reference
    )


def select_reclaimable_objects(candidates: tuple[ReclaimableObject, ...]) -> tuple[ReclaimableObject, ...]:
    """Select only Q53-eligible objects; this function performs no deletion."""

    if not isinstance(candidates, tuple):
        _capacity_reject("reclaim", "candidates must be a tuple", "INVALID_REQUEST")
    return tuple(candidate for candidate in candidates if is_reclaimable_object(candidate))


def _reject(field: str, reason: str, object_id: str = "model:unidentified") -> None:
    raise CassetteError(
        code="IDENTITY_MISMATCH",
        object_id=object_id,
        failed_invariant="Q1: complete immutable identity required",
        retryability="terminal",
        detail=f"{field}: {reason}",
    )


def _text(field: str, value: object, object_id: str) -> str:
    if not isinstance(value, str) or not value or value != value.strip():
        _reject(field, "nonempty text without surrounding whitespace required", object_id)
    return value


def _digest(field: str, value: object, object_id: str) -> str:
    normalized = _text(field, value, object_id).lower()
    algorithm, separator, hexadecimal = normalized.partition(":")
    if (separator != ":" or len(hexadecimal) != _DIGEST_HEX_LENGTHS.get(algorithm)
            or not set(hexadecimal) <= _HEX):
        _reject(
            field,
            f"expected one of {sorted(_DIGEST_HEX_LENGTHS)} with its exact hexadecimal length",
            object_id,
        )
    return f"{algorithm}:{hexadecimal}"


def _digests(field: str, values: object, object_id: str, *, empty: bool) -> tuple[str, ...]:
    if not isinstance(values, (list, tuple, set, frozenset)):
        _reject(field, "a digest collection is required", object_id)
    result = tuple(_digest(f"{field}[]", value, object_id) for value in values)
    if not empty and not result:
        _reject(field, "at least one digest is required", object_id)
    if len(set(result)) != len(result):
        _reject(field, "duplicate digests are forbidden", object_id)
    if any(not value.startswith("blake3:") for value in result):
        _reject(field, "Cassette revision identities must use BLAKE3", object_id)
    return tuple(sorted(result))


def digest_bytes(payload: bytes | bytearray | memoryview) -> str:
    """Return the sole Cassette-owned content digest used by Q1/Q51/Q57/Q62."""

    if not isinstance(payload, (bytes, bytearray, memoryview)):
        _reject("payload", "bytes, bytearray, or memoryview required", "content:unidentified")
    return f"blake3:{blake3(payload).hexdigest()}"


def canonical_bytes(value: object) -> bytes:
    """Return the sole RFC 8785 representation used for identity and manifests."""

    try:
        return rfc8785.dumps(value)
    except rfc8785.CanonicalizationError as error:
        _reject("canonical_value", str(error))


def _identity_record(material: IdentityTuple) -> dict:
    """Validate Q1 material and return the exact JSON-native identity preimage."""

    if not isinstance(material, IdentityTuple):
        _reject("identity_tuple", "IdentityTuple required")
    object_id = "model:unidentified"
    revision_kind = _text("revision_kind", material.revision_kind, object_id)
    if revision_kind not in _REVISION_KINDS:
        _reject("revision_kind", f"expected one of {sorted(_REVISION_KINDS)}", object_id)
    source_kind = _text("source_kind", material.source_kind, object_id)
    source_alias = _text("source_alias", material.source_alias, object_id)
    object_id = f"source:{source_kind}:{source_alias}"
    locator = _text("canonical_locator", material.canonical_locator, object_id)
    if material.requested_revision is not None:
        _text("requested_revision", material.requested_revision, object_id)
    if material.immutable_revision is None:
        _reject("immutable_revision", "mutable source reference has no immutable resolution", object_id)
    immutable_revision = _digest("immutable_revision", material.immutable_revision, object_id)

    if not isinstance(material.artifacts, (list, tuple)) or not material.artifacts:
        _reject("artifacts", "at least one resolved artifact is required", object_id)
    artifacts = []
    for artifact in material.artifacts:
        if not isinstance(artifact, ArtifactIdentity):
            _reject("artifacts[]", "ArtifactIdentity required", object_id)
        path = _text("artifacts[].path", artifact.path, object_id)
        if type(artifact.size) is not int or not 0 <= artifact.size <= _MAX_JSON_INTEGER:
            _reject("artifacts[].size", "an RFC 8785-safe nonnegative byte count is required", object_id)
        artifacts.append({"path": path, "size": artifact.size,
                          "digest": _digest("artifacts[].digest", artifact.digest, object_id)})
    if len({artifact["path"] for artifact in artifacts}) != len(artifacts):
        _reject("artifacts[].path", "paths must be unique", object_id)

    if not isinstance(material.format_versions, (list, tuple)) or not material.format_versions:
        _reject("format_versions", "at least one name and version pair is required", object_id)
    formats = []
    for item in material.format_versions:
        if not isinstance(item, (list, tuple)) or len(item) != 2:
            _reject("format_versions[]", "a name and version pair is required", object_id)
        formats.append((_text("format_versions[].name", item[0], object_id),
                        _text("format_versions[].version", item[1], object_id)))
    if len({name for name, _ in formats}) != len(formats):
        _reject("format_versions[].name", "names must be unique", object_id)

    if not isinstance(material.operator_set, (list, tuple, set, frozenset)):
        _reject("operator_set", "an operator collection is required", object_id)
    operators = tuple(_text("operator_set[]", value, object_id) for value in material.operator_set)
    if not operators or len(set(operators)) != len(operators):
        _reject("operator_set", "a nonempty set without duplicates is required", object_id)
    parents = _digests("parent_ids", material.parent_ids, object_id, empty=True)
    transform = None if material.transform_manifest_digest is None else _digest(
        "transform_manifest_digest", material.transform_manifest_digest, object_id
    )
    if transform is not None and not transform.startswith("blake3:"):
        _reject("transform_manifest_digest", "Cassette transform digests must use BLAKE3", object_id)
    if revision_kind == "source" and (parents or transform is not None):
        _reject("revision_binding", "source revisions cannot have parents or transforms", object_id)
    if revision_kind != "source" and (not parents or transform is None):
        _reject("revision_binding", "derived revisions require a parent and transform digest", object_id)

    canonical = {
        "source_kind": source_kind,
        "locator": locator,
        "immutable_revision": immutable_revision,
        "artifacts": sorted(artifacts, key=lambda artifact: artifact["path"]),
        "format_versions": [list(item) for item in sorted(formats)],
        "tensor_index_digest": _digest("tensor_index_digest", material.tensor_index_digest, object_id),
        "config_digest": _digest("config_digest", material.config_digest, object_id),
        "architecture": _text("architecture", material.architecture, object_id),
        "operator_set": sorted(operators),
        "tokenizer_digest": _digest("tokenizer_digest", material.tokenizer_digest, object_id),
        "processor_digest": _digest("processor_digest", material.processor_digest, object_id),
        "template_digest": _digest("template_digest", material.template_digest, object_id),
        "precision_scheme": _text("precision_scheme", material.precision_scheme, object_id),
        "license_digest": _digest("license_digest", material.license_digest, object_id),
        "parent_ids": list(parents),
        "transform_manifest_digest": transform,
    }
    return canonical


def model_identity(material: IdentityTuple) -> str:
    """Return I only when P(I) is complete, immutable, and correctly bound to its revision kind."""

    return digest_bytes(canonical_bytes(_identity_record(material)))


def _q57_reject(object_id: str, detail: str, code: str = "ROOT_INVALID") -> None:
    raise CassetteError(
        code=code,
        object_id=object_id,
        failed_invariant="Q57: canonical cartridge representation",
        retryability="retryable" if code in {"PAGE_CORRUPT", "SOURCE_UNAVAILABLE"} else "terminal",
        detail=detail,
    )


def _content_hex(value: object, object_id: str) -> str:
    if (not isinstance(value, str) or not value.startswith("blake3:") or len(value) != 71
            or not set(value[7:]) <= _HEX):
        _q57_reject(str(object_id), "a lowercase BLAKE3 digest is required")
    return value[7:]


def _unique_object(pairs: list[tuple[str, object]]) -> dict:
    value = {}
    for key, item in pairs:
        if key in value:
            raise ValueError(f"duplicate JSON key {key!r}")
        value[key] = item
    return value


def _read_exact(handle, length: int, object_id: str, description: str, io_extent=None) -> bytes:
    payload = bytearray()
    while len(payload) < length:
        count = length - len(payload)
        chunk = (handle.read(count) if io_extent is None else
                 observe_extent_io(io_extent, "PARSER_READ", handle.tell(), count, lambda: handle.read(count)))
        if not chunk:
            _q57_reject(object_id, f"{description} ended after {len(payload)} of {length} bytes")
        payload.extend(chunk)
    return bytes(payload)


_RESUMABLE_SHA256_STATE = struct.Struct("@64sIQ8I")
_GIT_BLOB_TAIL_STATE = struct.Struct('<QQ20s')


class _GitBlobTailHash:
    """Q51: a Git blob fitting one transfer tail has only empty and complete checkpoints."""

    def __init__(self, size, object_id):
        if type(size) is not int or not 0 <= size <= TRANSFER_CHUNK_BYTES:
            _reject('Git blob', 'resumable Git verification requires one bounded transfer tail', object_id)
        self.size, self.object_id, self.offset = size, object_id, 0
        self.value = artifact_hasher('git-sha1:', object_id, object_size=size).hexdigest()

    def update(self, payload):
        if type(payload) is not bytes or self.offset != 0 or len(payload) != self.size:
            _reject('Git blob', 'one complete Git blob tail is required', self.object_id)
        hasher = artifact_hasher('git-sha1:', self.object_id, object_size=self.size)
        hasher.update(payload)
        self.offset, self.value = len(payload), hasher.hexdigest()

    def copy(self):
        return copy.copy(self)

    def hexdigest(self):
        return self.value


def _git_blob_hash_state(payload, size, offset, object_id):
    if not isinstance(payload, bytes) or len(payload) != _GIT_BLOB_TAIL_STATE.size:
        _reject('serialized_hash_state', 'Git blob tail state has an invalid byte shape', object_id)
    stored_size, position, digest = _GIT_BLOB_TAIL_STATE.unpack(payload)
    hasher = _GitBlobTailHash(size, object_id)
    if (stored_size != size or type(offset) is not int or position != offset or offset not in {0, size}
            or (offset == 0 and digest.hex() != hasher.hexdigest())):
        _reject('serialized_hash_state', 'Git blob state differs from its exact tail boundary', object_id)
    hasher.offset, hasher.value = offset, digest.hex()
    return hasher


def git_blob_sha256(payload: bytes, expected_blob: str, object_id: str) -> str:
    """Q9/Q51: verify a Git blob before deriving its resumable transfer digest."""
    hasher = artifact_hasher('git-sha1:', object_id, object_size=len(payload))
    hasher.update(payload)
    if hasher.hexdigest() != expected_blob:
        raise CassetteError("SOURCE_REVISION_CHANGED", object_id,
                            "Q9: Git metadata bytes must match their immutable blob", "terminal",
                            "source bytes differ from the pinned Git blob")
    return "sha256:" + hashlib.sha256(payload).hexdigest()


def artifact_hasher(expected_digest: str, object_id: str, *, object_size: int | None = None):
    """Return the sole whole-artifact hasher for Q1/Q51/Q57 byte verification."""

    algorithm = expected_digest.partition(":")[0]
    if algorithm == "blake3":
        return blake3()
    if algorithm == "sha256":
        return hashlib.sha256()
    if algorithm == 'git-sha1':
        if type(object_size) is not int or object_size < 0:
            _reject('artifacts[].size', 'Git blob hashing requires its exact byte size', object_id)
        return hashlib.sha1(f'blob {object_size}\0'.encode('ascii'))
    _reject(
        "artifacts[].digest",
        "artifact byte verification requires a BLAKE3, SHA-256 or sized Git blob digest",
        object_id,
    )


def resumable_artifact_hasher(expected_digest: str, object_id: str, *, object_size: int | None = None):
    """Return Q51's SHA-256 continuation or one bounded Git blob tail accumulator."""

    if expected_digest.partition(':')[0] == 'git-sha1':
        return _GitBlobTailHash(object_size, object_id)
    if expected_digest.partition(":")[0] != "sha256":
        _reject(
            "artifacts[].digest",
            "resumable transfer requires an authoritative SHA-256 artifact digest",
            object_id,
        )
    return resumablesha256.sha256()


def artifact_hash_state(hasher, expected_digest: str, offset: int, object_id: str) -> str:
    """Serialize a bounded source-hash continuation at an exact durable byte boundary."""

    if expected_digest.partition(':')[0] == 'git-sha1':
        if not isinstance(hasher, _GitBlobTailHash):
            _reject('serialized_hash_state', 'a Git blob tail accumulator is required', object_id)
        payload = _GIT_BLOB_TAIL_STATE.pack(hasher.size, hasher.offset, bytes.fromhex(hasher.value))
        _git_blob_hash_state(payload, hasher.size, offset, object_id)
        return 'git-blob-tail-v1:' + payload.hex()
    try:
        payload = hasher.__getstate__()
    except (AttributeError, TypeError, ValueError) as error:
        _reject("serialized_hash_state", f"hasher state is unavailable: {error}", object_id)
    _validate_artifact_hash_state(payload, expected_digest, offset, object_id)
    return "sha256-state-v1:" + payload.hex()


def resume_artifact_hasher(state: str, expected_digest: str, offset: int, object_id: str,
                          *, object_size: int | None = None):
    """Restore one validated Q51 continuation without evaluating serialized code."""

    if expected_digest.partition(':')[0] == 'git-sha1':
        prefix = 'git-blob-tail-v1:'
        if (not isinstance(state, str) or not state.startswith(prefix)
                or len(state[len(prefix):]) != 2 * _GIT_BLOB_TAIL_STATE.size
                or not set(state[len(prefix):]) <= _HEX):
            _reject('serialized_hash_state', 'a bounded git-blob-tail-v1 state is required', object_id)
        return _git_blob_hash_state(bytes.fromhex(state[len(prefix):]), object_size, offset, object_id)
    if not isinstance(state, str) or not state.startswith("sha256-state-v1:"):
        _reject("serialized_hash_state", "a sha256-state-v1 value is required", object_id)
    encoded = state[16:]
    if len(encoded) != 2 * _RESUMABLE_SHA256_STATE.size or not set(encoded) <= _HEX:
        _reject("serialized_hash_state", "state payload is not lowercase hexadecimal", object_id)
    payload = bytes.fromhex(encoded)
    _validate_artifact_hash_state(payload, expected_digest, offset, object_id)
    hasher = resumable_artifact_hasher(expected_digest, object_id)
    try:
        hasher.__setstate__(payload)
    except (TypeError, ValueError) as error:
        _reject("serialized_hash_state", f"state restoration failed: {error}", object_id)
    return hasher


def _validate_artifact_hash_state(
    payload: object, expected_digest: str, offset: int, object_id: str
) -> None:
    if (not isinstance(payload, bytes) or len(payload) != _RESUMABLE_SHA256_STATE.size
            or type(offset) is not int or offset < 0):
        _reject("serialized_hash_state", "state size and byte offset must be exact", object_id)
    if expected_digest.partition(":")[0] != "sha256":
        _reject("artifacts[].digest", "serialized state requires SHA-256", object_id)
    _, buffered, processed_bits, *_ = _RESUMABLE_SHA256_STATE.unpack(payload)
    if buffered != offset % 64 or processed_bits != (offset - buffered) * 8:
        _reject("serialized_hash_state", "state counters do not match the contiguous byte offset", object_id)


def _safetensors_header(
    handle, object_id: str, artifact_hasher, io_extent=None
) -> tuple[int, int, dict, tuple[tuple, ...]]:
    prefix = _read_exact(handle, 8, object_id, "SafeTensors header length", io_extent)
    artifact_hasher.update(prefix)
    header_length = int.from_bytes(prefix, "little")
    file_size = os.fstat(handle.fileno()).st_size
    if not 0 < header_length <= SAFETENSORS_HEADER_BYTES or 8 + header_length > file_size:
        _q57_reject(object_id, "SafeTensors header length is outside its file or 100 MB limit")
    encoded = _read_exact(handle, header_length, object_id, "SafeTensors header", io_extent)
    artifact_hasher.update(encoded)
    if encoded[:1] != b"{":
        _q57_reject(object_id, "SafeTensors header must be complete UTF-8 JSON beginning with '{'")
    try:
        header = json.loads(encoded, object_pairs_hook=_unique_object)
    except (UnicodeDecodeError, json.JSONDecodeError, ValueError) as error:
        _q57_reject(object_id, f"invalid SafeTensors header: {error}")
    if not isinstance(header, dict):
        _q57_reject(object_id, "SafeTensors header must be an object")
    metadata = header.pop("__metadata__", {})
    if (not isinstance(metadata, dict) or len(metadata) > 1024
            or any(not isinstance(key, str) or not isinstance(value, str)
                   or not 0 < len(key) <= 256 or len(value) > 4096
                   or any(ord(character) < 32 or ord(character) == 127 for character in key)
                   for key, value in metadata.items())):
        _q57_reject(object_id, "SafeTensors metadata exceeds its bounded string map")

    data_size = file_size - 8 - header_length
    tensors = []
    for name, spec in header.items():
        if (not isinstance(name, str) or not 0 < len(name) <= 4096
                or any(ord(character) < 32 or ord(character) == 127 for character in name)
                or not isinstance(spec, dict)
                or set(spec) != {"dtype", "shape", "data_offsets"}):
            _q57_reject(object_id, f"tensor {name!r} lacks the exact SafeTensors fields")
        dtype, shape, offsets = spec["dtype"], spec["shape"], spec["data_offsets"]
        if dtype not in _SAFETENSORS_DTYPE_BITS:
            _q57_reject(object_id, f"tensor {name!r} has an unknown SafeTensors dtype")
        if (not isinstance(shape, list) or len(shape) > 64
                or any(type(dimension) is not int or not 0 <= dimension <= _MAX_UNSIGNED_BYTES
                       for dimension in shape)):
            _q57_reject(object_id, f"tensor {name!r} has an invalid shape")
        if (not isinstance(offsets, list) or len(offsets) != 2
                or any(type(offset) is not int for offset in offsets)):
            _q57_reject(object_id, f"tensor {name!r} has invalid data offsets")
        start, end = offsets
        if not 0 <= start <= end <= data_size:
            _q57_reject(object_id, f"tensor {name!r} points outside the SafeTensors byte buffer")
        elements = 1
        for dimension in shape:
            if dimension > _MAX_UNSIGNED_BYTES // max(elements, 1):
                _q57_reject(object_id, f"tensor {name!r} element count overflows")
            elements *= dimension
        bit_length = elements * _SAFETENSORS_DTYPE_BITS[dtype]
        if bit_length % 8 or end - start != bit_length // 8:
            _q57_reject(object_id, f"tensor {name!r} shape, dtype, and byte range disagree")
        tensors.append((name, dtype, tuple(shape), start, end))
    if not tensors:
        _q57_reject(object_id, "SafeTensors header contains no tensors")

    cursor = 0
    for name, _, _, start, end in sorted(tensors, key=lambda tensor: (tensor[3], tensor[4], tensor[0])):
        if start != cursor:
            relation = "overlaps another tensor" if start < cursor else "leaves a hole"
            _q57_reject(object_id, f"tensor {name!r} {relation} in the indexed byte buffer")
        cursor = end
    if cursor != data_size:
        _q57_reject(object_id, "SafeTensors byte buffer is not entirely indexed")
    return 8 + header_length, data_size, metadata, tuple(sorted(tensors))


def _gguf_header(
    handle, object_id: str, artifact_hasher, *, metadata_out: dict | None = None, header_only: bool = False
) -> tuple[int, int, dict, tuple[tuple, ...]]:
    """Parse one bounded GGUF v2/v3 header and return exact tensor byte intervals.

    metadata_out receives the complete parsed metadata. header_only parses a header with no tensor
    bytes after it, such as the verified header asset of an adopted GGUF, and skips the range proof.
    """

    header_start = handle.tell()
    file_size = handle.seek(0, os.SEEK_END)
    handle.seek(header_start)

    def take(length: int, description: str) -> bytes:
        if length < 0 or handle.tell() - header_start + length > _GGUF_HEADER_BYTES:
            _q57_reject(object_id, "GGUF header exceeds its 100 MB allocation bound")
        payload = _read_exact(handle, length, object_id, description)
        artifact_hasher.update(payload)
        return payload

    def scalar(format_code: str, description: str):
        return struct.unpack(format_code, take(struct.calcsize(format_code), description))[0]

    def string(
        description: str, *, empty: bool = False, allow_controls: bool = False
    ) -> str:
        length = scalar("<Q", f"{description} length")
        if length > _GGUF_HEADER_BYTES:
            _q57_reject(object_id, f"{description} exceeds the GGUF header bound")
        try:
            value = take(length, description).decode("utf-8")
        except UnicodeDecodeError as error:
            _q57_reject(object_id, f"{description} is not UTF-8: {error}")
        if (not value and not empty) or (not allow_controls and any(
            ord(character) < 32 or ord(character) == 127 for character in value
        )):
            _q57_reject(object_id, f"{description} contains empty or control-bearing text")
        return value

    def metadata_value(value_type: int, description: str, *, array_item: bool = False):
        if value_type in _GGUF_SCALARS:
            value = scalar(_GGUF_SCALARS[value_type], description)
            if isinstance(value, float) and not math.isfinite(value):
                _q57_reject(object_id, f"{description} is not finite")
            return value
        if value_type == 8:
            return string(description, empty=True, allow_controls=True)
        if value_type == 9 and not array_item:
            item_type = scalar("<I", f"{description} array type")
            count = scalar("<Q", f"{description} array count")
            if count > _GGUF_MAX_ITEMS or item_type == 9:
                _q57_reject(object_id, f"{description} has an unsupported or unbounded array")
            return [
                metadata_value(item_type, f"{description}[{index}]", array_item=True)
                for index in range(count)
            ]
        _q57_reject(object_id, f"{description} has unknown GGUF metadata type {value_type}")

    if take(4, "GGUF magic") != b"GGUF":
        _q57_reject(object_id, "GGUF magic is absent")
    version = scalar("<I", "GGUF version")
    if version not in {2, 3}:
        _q57_reject(object_id, f"GGUF version {version} is unsupported")
    tensor_count = scalar("<Q", "GGUF tensor count")
    metadata_count = scalar("<Q", "GGUF metadata count")
    if not 0 < tensor_count <= _GGUF_MAX_ITEMS or metadata_count > _GGUF_MAX_ITEMS:
        _q57_reject(object_id, "GGUF tensor or metadata count exceeds its bound")

    metadata = {}
    for index in range(metadata_count):
        key = string(f"GGUF metadata key {index}")
        if key in metadata:
            _q57_reject(object_id, f"GGUF metadata key {key!r} is duplicated")
        value_type = scalar("<I", f"GGUF metadata {key!r} type")
        metadata[key] = metadata_value(value_type, f"GGUF metadata {key!r}")

    tensor_rows = []
    names = set()
    for index in range(tensor_count):
        name = string(f"GGUF tensor name {index}")
        if name in names:
            _q57_reject(object_id, f"GGUF tensor name {name!r} is duplicated")
        names.add(name)
        dimensions = scalar("<I", f"GGUF tensor {name!r} rank")
        if dimensions > 64:
            _q57_reject(object_id, f"GGUF tensor {name!r} exceeds the rank bound")
        wire_shape = tuple(
            scalar("<Q", f"GGUF tensor {name!r} dimension {dimension}")
            for dimension in range(dimensions)
        )
        tensor_type = scalar("<I", f"GGUF tensor {name!r} type")
        if tensor_type not in _GGUF_TENSOR_TYPES:
            _q57_reject(object_id, f"GGUF tensor {name!r} uses unsupported type {tensor_type}")
        offset = scalar("<Q", f"GGUF tensor {name!r} offset")
        dtype, block_elements, block_bytes = _GGUF_TENSOR_TYPES[tensor_type]
        elements = 1
        for dimension in wire_shape:
            if dimension > _MAX_UNSIGNED_BYTES // max(elements, 1):
                _q57_reject(object_id, f"GGUF tensor {name!r} element count overflows")
            elements *= dimension
        if elements and (
            not wire_shape
            or wire_shape[0] % block_elements
            or elements % block_elements
        ):
            _q57_reject(object_id, f"GGUF tensor {name!r} shape does not align to its block type")
        length = elements // block_elements * block_bytes if elements else 0
        tensor_rows.append((name, dtype, tuple(reversed(wire_shape)), offset, offset + length))

    alignment = metadata.get("general.alignment", 32)
    if (
        type(alignment) is not int
        or not 1 <= alignment <= PAGE_BYTES
        or alignment & (alignment - 1)
    ):
        _q57_reject(object_id, "GGUF general.alignment must be a power of two within one page")
    padding = (-handle.tell()) % alignment
    if padding and any(take(padding, "GGUF data alignment padding")):
        _q57_reject(object_id, "GGUF data alignment padding must be zero")
    data_start = handle.tell()
    data_size = file_size - data_start
    if data_size < 0:
        _q57_reject(object_id, "GGUF header extends beyond the source file")
    if metadata_out is not None:
        metadata_out.update(metadata)
    if header_only:
        return data_start, 0, {"version": str(version)}, tuple(sorted(tensor_rows))

    cursor = 0
    for name, _, _, start, end in sorted(tensor_rows, key=lambda row: (row[3], row[4], row[0])):
        if start % alignment or not 0 <= start <= end <= data_size or start < cursor:
            _q57_reject(object_id, f"GGUF tensor {name!r} has an overlapping, unaligned, or external range")
        cursor = end
    summary = {
        "alignment": str(alignment),
        "metadata_digest": digest_bytes(canonical_bytes(metadata)),
        "version": str(version),
    }
    export_sidecar = metadata.get("cassette.export.v1")
    if isinstance(export_sidecar, str):
        summary["cassette.export.v1"] = export_sidecar
    return data_start, data_size, summary, tuple(sorted(tensor_rows))


def _tensor_maps(tensors: tuple[tuple, ...], page_digests: list[str]) -> tuple[TensorMap, ...]:
    maps = []
    for name, dtype, shape, start, end in tensors:
        spans = []
        cursor = start
        while cursor < end:
            page_number, offset = divmod(cursor, PAGE_BYTES)
            length = min(end - cursor, PAGE_BYTES - offset)
            spans.append(TensorSpan(page_digests[page_number], offset, length, cursor - start))
            cursor += length
        maps.append(TensorMap(name, shape, dtype, tuple(spans)))
    return tuple(maps)


def _file_digest(path: Path) -> str:
    digest = blake3()
    with path.open("rb") as handle:
        while payload := handle.read(PAGE_BYTES):
            digest.update(payload)
    return f"blake3:{digest.hexdigest()}"


def _clone_extent(source_fd: int, destination: Path, object_id: str) -> None:
    """Create one APFS copy-on-write inode; failure forbids a full-copy fallback under Q4."""

    if _FCLONEFILEAT is None:
        _q57_reject(
            object_id,
            "copy-on-write extent adoption requires the macOS fclonefileat primitive",
            "DURABILITY_UNSUPPORTED",
        )
    directory_fd = None
    try:
        directory_fd = os.open(destination.parent, os.O_RDONLY)
        result = _FCLONEFILEAT(source_fd, directory_fd, os.fsencode(destination.name), 0)
    except OSError as error:
        if error.errno == errno.ENOSPC:
            raise
        _q57_reject(
            object_id,
            f"copy-on-write extent adoption failed before clone completion: {error}",
            "DURABILITY_UNSUPPORTED",
        )
    finally:
        if directory_fd is not None:
            os.close(directory_fd)
    if result != 0:
        error = OSError(ctypes.get_errno(), os.strerror(ctypes.get_errno()))
        if error.errno == errno.ENOSPC:
            raise error
        _q57_reject(
            object_id,
            f"copy-on-write extent adoption is unavailable and a full parameter copy is forbidden: {error}",
            "DURABILITY_UNSUPPORTED",
        )


def stage_conversion_extent(
    source_fd: int,
    cartridge: str | Path,
    target_size: int,
    target_digest: str,
    object_id: str,
    growth_chunks=(),
    *,
    capacity_controller: CapacityCoordinator | None = None,
    operation_id: str | None = None,
) -> Path:
    """Resume one COW identity, shrink, or page-bounded grow transform into immutable storage."""

    if (
        type(source_fd) is not int
        or type(target_size) is not int
        or not 0 < target_size <= ADOPTED_SEGMENT_BYTES
        or not isinstance(target_digest, str)
        or not isinstance(object_id, str)
        or not object_id
    ):
        _q57_reject(str(object_id), "conversion extent arguments are malformed", "INVALID_REQUEST")
    target_name = _content_hex(target_digest, object_id)
    try:
        source_stat = os.fstat(source_fd)
    except OSError as error:
        _q57_reject(object_id, f"conversion source descriptor is unavailable: {error}", "SOURCE_UNAVAILABLE")
    if not stat.S_ISREG(source_stat.st_mode):
        _q57_reject(object_id, "conversion source descriptor is not a regular file", "INVALID_REQUEST")
    source_size = source_stat.st_size
    cartridge = Path(cartridge)
    operation_id = operation_id or f"conversion-{target_name}"
    capacity_controller = _capacity_coordinator(
        cartridge, capacity_controller, operation_id
    )
    try:
        chunks = tuple(growth_chunks)
    except TypeError:
        _q57_reject(object_id, "growth chunks must be iterable", "INVALID_REQUEST")
    if target_size <= source_size and chunks:
        _q57_reject(object_id, "identity and shrink transforms cannot carry growth chunks")
    if target_size > source_size:
        if any(
            not isinstance(chunk, bytes) or not 0 < len(chunk) <= PAGE_BYTES
            for chunk in chunks
        ):
            _q57_reject(
                object_id,
                "growth chunks must be nonempty bytes bounded by one canonical page",
                "INVALID_REQUEST",
            )
        if sum(map(len, chunks)) != target_size - source_size:
            _q57_reject(object_id, "growth chunks do not fill the declared target extent")
    directory = cartridge / "segments"
    if not directory.exists():
        _claimed_directories(
            capacity_controller,
            operation_id,
            f"conversion:{target_name}:directory",
            directory,
            object_id,
        )
    destination = directory / target_name
    pending = destination.with_name(f".{target_name}.pending")

    def exact(path: Path) -> bool:
        try:
            return path.stat().st_size == target_size and _file_digest(path) == target_digest
        except OSError:
            return False

    if destination.exists():
        if not exact(destination):
            _q57_reject(target_digest, "existing conversion segment is corrupt", "PAGE_CORRUPT")
        if destination.stat().st_mode & 0o222:
            try:
                _claimed_store_write(
                    capacity_controller,
                    operation_id,
                    f"conversion:{target_name}:seal-existing",
                    write=lambda: destination.chmod(0o400),
                )
            except OSError as error:
                _q57_reject(
                    target_digest,
                    f"existing conversion segment cannot be made read-only: {error}",
                    "DURABILITY_UNSUPPORTED",
                )
        return destination
    if pending.exists() and exact(pending):
        transition = CapacityTransition(
            operation_id,
            f"conversion:{target_name}:resume-publication",
            declared_writes=2,
            write_bytes=(0, 0),
        )

        def publish_resumed(claim: CapacityClaim) -> Path:
            _fullsync_file(pending, object_id)
            execute_claimed_write(claim, lambda: pending.chmod(0o400))
            execute_claimed_write(claim, lambda: os.replace(pending, destination))
            _sync_directory(directory, object_id)
            return destination

        return _run_claimed_writes(capacity_controller, transition, publish_resumed)

    pending.unlink(missing_ok=True)
    write_bytes = [0, 0]
    if target_size < source_size:
        write_bytes.append(0)
    elif target_size > source_size:
        write_bytes.extend(len(chunk) for chunk in chunks)
    write_bytes.extend((0, 0))
    transition = CapacityTransition(
        operation_id,
        f"conversion:{target_name}:materialize",
        payload_bytes=sum(map(len, chunks)),
        declared_writes=len(write_bytes),
        write_bytes=tuple(write_bytes),
    )

    def materialize(claim: CapacityClaim) -> Path:
        execute_claimed_write(claim, lambda: _clone_extent(source_fd, pending, object_id))
        execute_claimed_write(claim, lambda: pending.chmod(0o600))
        if target_size < source_size:
            execute_claimed_write(claim, lambda: os.truncate(pending, target_size))
        elif target_size > source_size:
            cursor = source_size
            with pending.open("r+b", buffering=0) as handle:
                for chunk in chunks:
                    handle.seek(cursor)

                    def append(chunk=chunk) -> None:
                        if handle.write(chunk) != len(chunk):
                            raise OSError(errno.ENOSPC, "conversion growth write was incomplete")

                    execute_claimed_write(claim, append)
                    cursor += len(chunk)
        if not exact(pending):
            _q57_reject(
                object_id,
                "conversion readback differs from the declared target digest",
                "SOURCE_REVISION_CHANGED",
            )
        _fullsync_file(pending, object_id)
        execute_claimed_write(claim, lambda: pending.chmod(0o400))
        execute_claimed_write(claim, lambda: os.replace(pending, destination))
        _sync_directory(directory, object_id)
        return destination

    try:
        return _run_claimed_writes(capacity_controller, transition, materialize)
    except CassetteError:
        raise
    except OSError as error:
        _q57_reject(
            object_id,
            f"conversion extent cannot commit: {error}",
            "DURABILITY_UNSUPPORTED",
        )


def _write_segments(
    cartridge: Path,
    pages,
    *,
    capacity_controller: CapacityCoordinator | None = None,
    operation_id: str | None = None,
    boundary_id: str = "segments",
) -> tuple[PageLocation, ...]:
    """Write each content segment through one exact multi-write durable transition."""

    operation_id = operation_id or f"segments-{uuid.uuid4().hex}"
    capacity_controller = _capacity_coordinator(
        cartridge, capacity_controller, operation_id
    )
    directory = cartridge / "segments"
    if not directory.exists():
        _claimed_directories(
            capacity_controller,
            operation_id,
            f"{boundary_id}:directory",
            directory,
            boundary_id,
        )
    locations: list[PageLocation] = []
    pending: list[tuple[str, bytes, int]] = []
    segment_length = 0

    def finish() -> None:
        nonlocal pending, segment_length
        if not pending:
            return
        segment_hasher = blake3()
        for _, payload, _ in pending:
            segment_hasher.update(payload)
        segment_id = f"blake3:{segment_hasher.hexdigest()}"
        destination = directory / _content_hex(segment_id, segment_id)
        if destination.exists():
            if _file_digest(destination) != segment_id:
                _q57_reject(segment_id, "existing segment bytes do not match their name", "PAGE_CORRUPT")
        else:
            transition = CapacityTransition(
                operation_id=operation_id,
                boundary_id=f"{boundary_id}:{_content_hex(segment_id, segment_id)}",
                payload_bytes=segment_length,
                declared_writes=len(pending) + 2,
                write_bytes=(0, *tuple(len(payload) for _, payload, _ in pending), 0),
            )

            def write_segment(claim: CapacityClaim) -> None:
                temporary = None
                temporary_path = None
                try:
                    def create_temporary() -> None:
                        nonlocal temporary, temporary_path
                        temporary = tempfile.NamedTemporaryFile(
                            mode="w+b",
                            buffering=0,
                            dir=directory,
                            prefix=".pending-",
                            delete=False,
                        )
                        temporary_path = Path(temporary.name)

                    execute_claimed_write(claim, create_temporary)
                    for _, payload, _ in pending:
                        def append(payload=payload) -> None:
                            if temporary.write(payload) != len(payload):
                                raise OSError(errno.ENOSPC, "segment write was incomplete")

                        execute_claimed_write(claim, append)
                    temporary.close()
                    temporary = None
                    _fullsync_file(temporary_path, f"segment:{segment_id}")
                    execute_claimed_write(
                        claim, lambda: os.replace(temporary_path, destination)
                    )
                    temporary_path = None
                    _sync_directory(directory, f"segment:{segment_id}")
                finally:
                    if temporary is not None:
                        temporary.close()
                    if temporary_path is not None:
                        temporary_path.unlink(missing_ok=True)

            _run_claimed_writes(capacity_controller, transition, write_segment)
        locations.extend(
            PageLocation(page_digest, segment_id, offset, len(payload))
            for page_digest, payload, offset in pending
        )
        pending = []
        segment_length = 0

    for page_digest, payload in pages:
        if not isinstance(payload, bytes) or not 0 < len(payload) <= PAGE_BYTES:
            _q57_reject(str(page_digest), "content pages must contain at most 4 MiB")
        if digest_bytes(payload) != page_digest:
            _q57_reject(str(page_digest), "content page digest does not match its payload", "PAGE_CORRUPT")
        if segment_length and segment_length + len(payload) > SEGMENT_BYTES:
            finish()
        pending.append((page_digest, payload, segment_length))
        segment_length += len(payload)
    finish()
    return tuple(locations)


def _index_path(cartridge: Path, root_digest: str) -> Path:
    return cartridge / "indexes" / _content_hex(root_digest, root_digest)


def _write_index(
    cartridge: Path,
    root_digest: str,
    locations: tuple[PageLocation, ...],
    *,
    capacity_controller: CapacityCoordinator,
    operation_id: str,
    boundary_id: str,
) -> None:
    by_page = {location.page_digest: location for location in locations}
    if len(by_page) != len(locations):
        _q57_reject(root_digest, "physical page index contains duplicate page identities")
    payload = b"".join(
        _INDEX_RECORD.pack(
            bytes.fromhex(_content_hex(location.page_digest, location.page_digest)),
            bytes.fromhex(_content_hex(location.segment_id, location.segment_id)),
            location.offset,
            location.length,
        )
        for location in sorted(locations, key=lambda item: item.page_digest)
    )
    path = _index_path(cartridge, root_digest)
    _claimed_durable_replace(
        capacity_controller,
        operation_id,
        boundary_id,
        path,
        payload,
        f"index:{root_digest}",
        "index_bytes",
    )


def _decode_index(payload: bytes, root_digest: str) -> dict[str, PageLocation]:
    if len(payload) % _INDEX_RECORD.size:
        _q57_reject(root_digest, "physical page index has a partial fixed-schema record")
    locations = {}
    for position in range(0, len(payload), _INDEX_RECORD.size):
        page, segment, offset, length = _INDEX_RECORD.unpack_from(payload, position)
        location = PageLocation(f"blake3:{page.hex()}", f"blake3:{segment.hex()}", offset, length)
        if location.page_digest in locations or not 0 < length <= PAGE_BYTES:
            _q57_reject(root_digest, "physical page index has a duplicate or invalid page record")
        locations[location.page_digest] = location
    return locations


def _read_index(cartridge: Path, root_digest: str) -> dict[str, PageLocation]:
    path = _index_path(cartridge, root_digest)
    try:
        payload = path.read_bytes()
    except OSError as error:
        _q57_reject(root_digest, f"physical page index is unavailable: {error}")
    return _decode_index(payload, root_digest)


# Trace sequence memo: path string -> (last seq, size, st_dev, st_ino). The target is an
# operator-owned append file with one writer; numbering rescans the file only on first sight
# or after truncation/replacement, never once per event on a growing log.
_PAGE_TRACE_STATE: dict[str, tuple[int, int, int, int]] = {}


def _page_trace(object_id: str, event: dict) -> None:
    """Q42 build instruction: append one opt-in physical read event to the captured page trace.

    Inert unless the operator sets CASSETTE_PAGE_TRACE to an append-target JSONL path. Events are
    written only by the two physical read primitives, _read_page ("page_read": one verified page)
    and _segment_pass ("segment_read": one sequential drive request), so a read is recorded once
    however many tensors consume it. Every event names the root whose verification or execution
    issued the read: one operation can read under several roots (the broker serves the currently
    published generation of a model identity, and committed steps publish new roots), so the trace
    cannot inherit one root for the whole capture. The sequence number comes from _PAGE_TRACE_STATE
    and rescans the file only when the path is new, was replaced (device/inode changed), or shrank
    (truncation). A trace write failure terminates with the typed INVALID_REQUEST error; the read
    path never substitutes or swallows it (Q20).
    """

    path = os.environ.get("CASSETTE_PAGE_TRACE")
    if not path:
        return
    target = Path(path)
    try:
        stat = target.stat() if target.is_file() else None
        state = _PAGE_TRACE_STATE.get(str(target))
        if (stat is not None and state is not None
                and state[2:] == (stat.st_dev, stat.st_ino) and stat.st_size >= state[1]):
            seq = state[0] + 1
        else:
            seq = sum(1 for _line in target.open("r", encoding="utf-8")) if target.is_file() else 0
        with target.open("a", encoding="utf-8") as handle:
            handle.write(json.dumps({"seq": seq, **event}, sort_keys=True) + "\n")
        written = target.stat()
        _PAGE_TRACE_STATE[str(target)] = (seq, written.st_size, written.st_dev, written.st_ino)
    except OSError as error:
        _q57_reject(object_id, f"page trace write failed: {error}", "INVALID_REQUEST")


def _read_page(cartridge: Path, location: PageLocation, root_digest: str | None = None,
               delivery: tuple[str, int, int] | None = None) -> bytes:
    """Read and verify one page; root_digest and delivery (tensor, start, end) only label the trace."""
    path = cartridge / "segments" / _content_hex(location.segment_id, location.segment_id)
    try:
        with path.open("rb") as handle:
            handle.seek(location.offset)
            payload = handle.read(location.length)
    except OSError as error:
        _q57_reject(location.page_digest, f"segment read failed: {error}", "PAGE_CORRUPT")
    if len(payload) != location.length or digest_bytes(payload) != location.page_digest:
        _q57_reject(location.page_digest, "resolved page bytes do not match their identity", "PAGE_CORRUPT")
    if os.environ.get("CASSETTE_PAGE_TRACE"):
        # A bulk or recovery read serves whole pages to many tensors; only read_tensor names one delivery.
        event = {"kind": "page_read", "root_digest": root_digest, "page_digest": location.page_digest,
                 "page_read": {"segment_id": location.segment_id, "segment_offset": location.offset,
                               "length": location.length}}
        if delivery is not None:
            event.update(tensor=delivery[0], tensor_bytes={"start": delivery[1], "end": delivery[2]})
        _page_trace(root_digest or location.page_digest, event)
    return payload


def _material_from_provenance(provenance: object, root_digest: str) -> tuple[IdentityTuple, dict]:
    fields = {"revision_kind", "source_alias", "requested_revision", "identity_material", "containers"}
    if not isinstance(provenance, dict) or set(provenance) != fields:
        _q57_reject(root_digest, "root provenance lacks the exact Q1 evidence fields")
    record = provenance["identity_material"]
    artifacts = record.get("artifacts") if isinstance(record, dict) else None
    if (not isinstance(record, dict) or set(record) != _IDENTITY_RECORD_FIELDS
            or not isinstance(artifacts, list)
            or any(not isinstance(item, dict) or set(item) != {"path", "size", "digest"}
                   for item in artifacts)):
        _q57_reject(root_digest, "root provenance contains malformed Q1 identity material")
    try:
        material = IdentityTuple(
            revision_kind=provenance["revision_kind"],
            source_kind=record["source_kind"],
            source_alias=provenance["source_alias"],
            canonical_locator=record["locator"],
            requested_revision=provenance["requested_revision"],
            immutable_revision=record["immutable_revision"],
            artifacts=tuple(ArtifactIdentity(**item) for item in artifacts),
            format_versions=record["format_versions"],
            tensor_index_digest=record["tensor_index_digest"],
            config_digest=record["config_digest"],
            architecture=record["architecture"],
            operator_set=record["operator_set"],
            tokenizer_digest=record["tokenizer_digest"],
            processor_digest=record["processor_digest"],
            template_digest=record["template_digest"],
            precision_scheme=record["precision_scheme"],
            license_digest=record["license_digest"],
            parent_ids=record["parent_ids"],
            transform_manifest_digest=record["transform_manifest_digest"],
        )
        normalized = _identity_record(material)
    except (CassetteError, TypeError, ValueError) as error:
        _q57_reject(root_digest, f"root Q1 identity evidence is invalid: {error}")
    if normalized != record:
        _q57_reject(root_digest, "root Q1 identity evidence is not in canonical form")

    containers = provenance["containers"]
    if (not isinstance(containers, list)
            or any(not isinstance(item, dict) or set(item) != {"path", "format", "metadata"}
                   or item["format"] not in {"gguf", "safetensors", "json"}
                   or not isinstance(item["metadata"], dict)
                   or any(not isinstance(key, str) or not isinstance(value, str)
                          for key, value in item["metadata"].items())
                   for item in containers)
            or [item["path"] for item in containers] != [item["path"] for item in artifacts]):
        _q57_reject(root_digest, "root container provenance does not match its Q1 artifacts")
    return material, record


def _merkle_root(leaves: list[dict]) -> str:
    encoded = sorted(canonical_bytes(leaf) for leaf in leaves)
    layer = [blake3(b"\x00" + leaf).digest() for leaf in encoded]
    while len(layer) > 1:
        if len(layer) % 2:
            layer.append(layer[-1])
        layer = [
            blake3(b"\x01" + layer[index] + layer[index + 1]).digest()
            for index in range(0, len(layer), 2)
        ]
    return f"blake3:{layer[0].hex()}"


def _root_integrity(root: dict, locations: tuple[PageLocation, ...]) -> str:
    manifest = {
        field: root[field]
        for field in sorted(_ROOT_FIELDS - {"integrity_root", "semantic_assets"})
    }
    leaves = [{"kind": "manifest", "name": "root", "value": manifest}]
    leaves.extend(
        {"kind": "page", "digest": location.page_digest, "length": location.length}
        for location in locations
    )
    leaves.extend(
        {"kind": "semantic_asset", "name": name, "value": value}
        for name, value in root["semantic_assets"].items()
    )
    return _merkle_root(leaves)


def _root_page_digests(root: dict) -> set[str]:
    """Return every base-tensor and ordered-delta page governed by one logical root."""
    return {
        span["page_digest"]
        for tensor_map in root["tensor_maps"]
        for span in tensor_map["spans"]
    } | {
        page_digest
        for delta in root["deltas"]
        for page_digest in delta["ordered_page_digests"]
    }


def _verify_root(root: object, root_digest: str, locations: dict[str, PageLocation]) -> None:
    defects = validate("root", root)
    if defects or not isinstance(root, dict) or set(root) != _ROOT_FIELDS:
        detail = "; ".join(defects[:3]) if defects else "root has an incorrect field set"
        _q57_reject(root_digest, f"root schema validation failed: {detail}")
    material, record = _material_from_provenance(root["provenance"], root_digest)
    if model_identity(material) != root["identity"]:
        _q57_reject(root_digest, "root Q1 identity does not match its recorded identity material")
    semantic_assets = {
        "processor": record["processor_digest"],
        "template": record["template_digest"],
        "tokenizer": record["tokenizer_digest"],
    }
    if (root["parents"] != record["parent_ids"]
            or root["operators"] != record["operator_set"]
            or root["semantic_assets"] != semantic_assets):
        _q57_reject(root_digest, "root bindings disagree with their Q1 identity material")
    delta_ids = []
    for delta in root["deltas"]:
        body = {name: delta[name] for name in delta if name != "delta_id"}
        if delta["delta_id"] != digest_bytes(canonical_bytes(body)):
            _q57_reject(root_digest, "training delta identity does not match its ordered record")
        delta_ids.append(delta["delta_id"])
    if len(delta_ids) != len(set(delta_ids)):
        _q57_reject(root_digest, "root contains duplicate training delta identities")
    if material.revision_kind == "tuned" and root["deltas"] and (
        len(root["parents"]) != 1
        or root["deltas"][-1]["base_identity"] != root["parents"][0]
        or record["transform_manifest_digest"]
        != digest_bytes(canonical_bytes(root["deltas"]))
    ):
        _q57_reject(
            root_digest,
            "tuned root does not bind its immediate parent and complete ordered delta record",
        )
    required = _root_page_digests(root)
    if set(locations) != required:
        _q57_reject(root_digest, "physical page index does not match the logical root")
    ordered_locations = tuple(sorted(locations.values(), key=lambda item: item.page_digest))
    if root["integrity_root"] != _root_integrity(root, ordered_locations):
        _q57_reject(root_digest, "root integrity aggregate does not cover its pages and manifests")


_PROVED_ROOTS: set[tuple[str, str]] = set()


def load_root(cartridge: str | Path, root_digest: str) -> dict:
    """Load one immutable root only when its bytes, Q1 evidence, index, and aggregate agree."""

    cartridge = Path(cartridge)
    path = cartridge / "roots" / _content_hex(root_digest, root_digest)
    try:
        payload = path.read_bytes()
        root = json.loads(payload, object_pairs_hook=_unique_object)
    except (OSError, UnicodeDecodeError, json.JSONDecodeError, ValueError) as error:
        _q57_reject(root_digest, f"root manifest is unavailable or malformed: {error}")
    if digest_bytes(payload) != root_digest:
        _q57_reject(root_digest, "root manifest is not the requested canonical object")
    try:
        index = _index_path(cartridge, root_digest).read_bytes()
    except OSError as error:
        _q57_reject(root_digest, f"physical page index is unavailable: {error}")
    # Q60: both files are read and hashed on every call. Canonical form and structure are functions of those
    # bytes alone, so a digest pair proved once in this process is not proved again for every tensor read.
    proof = (root_digest, digest_bytes(index))
    if proof not in _PROVED_ROOTS:
        if canonical_bytes(root) != payload:
            _q57_reject(root_digest, "root manifest is not the requested canonical object")
        _verify_root(root, root_digest, _decode_index(index, root_digest))
        _PROVED_ROOTS.add(proof)
    return root


def inspect_safetensors(source: str | Path | int, expected_digest: str, *, io_observer=None,
                        observe_process_reads=False) -> dict:
    """Parse one bounded SafeTensors header without loading or executing repository material."""

    if io_observer is not None and not callable(io_observer):
        _q57_reject("source:observer", "SafeTensors observer must be callable", "INVALID_REQUEST")
    if type(observe_process_reads) is not bool or (observe_process_reads and io_observer is None):
        _q57_reject("source:observer", "process read samples require a SafeTensors observer", "INVALID_REQUEST")
    descriptor = None
    original_offset = None
    if type(source) is int:
        object_id = f"source:descriptor:{source}"
        try:
            source_stat = os.fstat(source)
            if not stat.S_ISREG(source_stat.st_mode):
                _q57_reject(object_id, "SafeTensors inspection requires one regular-file descriptor")
            original_offset = os.lseek(source, 0, os.SEEK_CUR)
            descriptor = os.dup(source)
            os.lseek(descriptor, 0, os.SEEK_SET)
            handle = os.fdopen(descriptor, "rb", closefd=True)
            descriptor = None
        except OSError as error:
            _q57_reject(object_id, f"SafeTensors descriptor is unavailable: {error}", "SOURCE_UNAVAILABLE")
    else:
        try:
            path = Path(source)
        except TypeError:
            _q57_reject("source:unidentified", "SafeTensors inspection requires one local path or descriptor")
        object_id = f"source:{path.name}"
        try:
            handle = path.open("rb")
        except OSError as error:
            _q57_reject(object_id, f"SafeTensors source is unavailable: {error}", "SOURCE_UNAVAILABLE")
    hasher = artifact_hasher(expected_digest, object_id)
    try:
        with handle:
            data_start, data_size, metadata, tensors = _safetensors_header(
                handle, object_id, hasher,
                None if io_observer is None else TransferExtent(
                    handle.fileno(), 0, os.fstat(handle.fileno()).st_size, object_id, io_observer, observe_process_reads)
            )
    except OSError as error:
        _q57_reject(object_id, f"SafeTensors source is unavailable: {error}", "SOURCE_UNAVAILABLE")
    finally:
        if descriptor is not None:
            os.close(descriptor)
        if original_offset is not None:
            try:
                os.lseek(source, original_offset, os.SEEK_SET)
            except OSError:
                pass
    return {
        "data_start": data_start,
        "data_size": data_size,
        "metadata": metadata,
        "tensors": [
            {
                "semantic_tensor_id": name,
                "dtype": dtype,
                "shape": list(shape),
                "offset": start,
                "length": end - start,
            }
            for name, dtype, shape, start, end in tensors
        ],
    }


def read_gguf_header(source: int | bytes, object_id: str) -> dict:
    """Q1/Q52: parse a GGUF header from a source descriptor or from its verified header bytes.

    Returns the byte offset of the tensor data, the complete metadata, and every tensor as a
    row-major shape with its interval inside the tensor data. Nothing is hashed here: adoption
    proves the whole artifact digest and the store proves every header page it serves.
    """

    import io

    metadata: dict = {}
    null_hasher = hashlib.sha256()
    original_offset = None
    try:
        if type(source) is int:
            # A duplicated descriptor shares the file offset, so the caller's offset is restored afterwards.
            original_offset = os.lseek(source, 0, os.SEEK_CUR)
            handle = os.fdopen(os.dup(source), "rb", closefd=True)
            header_only = False
        else:
            handle = io.BytesIO(source)
            header_only = True
        with handle:
            handle.seek(0)
            data_start, _, summary, tensors = _gguf_header(
                handle, object_id, null_hasher, metadata_out=metadata, header_only=header_only)
    except OSError as error:
        _q57_reject(object_id, f"GGUF source is unavailable: {error}", "SOURCE_UNAVAILABLE")
    finally:
        if original_offset is not None:
            os.lseek(source, original_offset, os.SEEK_SET)
    return {
        "data_start": data_start,
        "version": summary["version"],
        "metadata": metadata,
        "tensors": [
            {"semantic_tensor_id": name, "dtype": dtype, "shape": list(shape), "offset": start, "length": end - start}
            for name, dtype, shape, start, end in tensors
        ],
    }


def _cartridge_root_payload(
    material: IdentityTuple,
    identity_record: dict,
    containers: list[dict],
    tensor_maps: list[dict],
    locations: tuple[PageLocation, ...],
    plans: list[dict] | None = None,
    deltas: list[dict] | None = None,
) -> tuple[bytes, str]:
    """Return the one canonical root payload and its content identity without writing."""

    root = {
        "identity": model_identity(material),
        "parents": identity_record["parent_ids"],
        "provenance": {
            "revision_kind": material.revision_kind,
            "source_alias": material.source_alias,
            "requested_revision": material.requested_revision,
            "identity_material": identity_record,
            "containers": containers,
        },
        "semantic_assets": {
            "processor": identity_record["processor_digest"],
            "template": identity_record["template_digest"],
            "tokenizer": identity_record["tokenizer_digest"],
        },
        "tensor_maps": tensor_maps,
        "operators": identity_record["operator_set"],
        "plans": [] if plans is None else plans,
        "deltas": [] if deltas is None else deltas,
    }
    root["integrity_root"] = _root_integrity(
        root, tuple(sorted(locations, key=lambda item: item.page_digest))
    )
    payload = canonical_bytes(root)
    return payload, digest_bytes(payload)


def _write_cartridge_root(
    cartridge: Path,
    material: IdentityTuple,
    identity_record: dict,
    containers: list[dict],
    tensor_maps: list[dict],
    locations: tuple[PageLocation, ...],
    plans: list[dict] | None = None,
    deltas: list[dict] | None = None,
    *,
    durable: bool = False,
    capacity_controller: CapacityTransitionController | None = None,
    operation_id: str | None = None,
    boundary_id: str | None = None,
) -> str:
    payload, root_digest = _cartridge_root_payload(
        material,
        identity_record,
        containers,
        tensor_maps,
        locations,
        plans,
        deltas,
    )
    operation_id = operation_id or f"root-{_content_hex(root_digest, root_digest)}"
    capacity_controller = _capacity_coordinator(
        cartridge, capacity_controller, operation_id
    )
    boundary = boundary_id or f"root:{root_digest}"
    indexed_locations = {location.page_digest: location for location in locations}
    index_path = _index_path(cartridge, root_digest)

    if index_path.exists() and _read_index(cartridge, root_digest) != indexed_locations:
        _q57_reject(root_digest, "existing physical page index does not match its root")
    index_write_required = not index_path.exists()

    if index_write_required:
        _write_index(
            cartridge,
            root_digest,
            locations,
            capacity_controller=capacity_controller,
            operation_id=operation_id,
            boundary_id=f"{boundary}:index",
        )
    path = cartridge / "roots" / _content_hex(root_digest, root_digest)
    if path.exists() and path.read_bytes() != payload:
        _q57_reject(root_digest, "existing root bytes do not match their name")
    root_write_required = not path.exists()

    if root_write_required:
        _claimed_durable_replace(
            capacity_controller,
            operation_id,
            f"{boundary}:root",
            path,
            payload,
            f"root:{root_digest}",
            "root_bytes",
        )
    load_root(cartridge, root_digest)
    return root_digest


def _import_tensor_containers(
    source: Mapping[str, str | Path],
    cartridge: str | Path,
    material: IdentityTuple,
    *,
    container_format: str,
    parser,
    codec: str,
    capacity_controller: CapacityCoordinator | None = None,
    operation_id: str | None = None,
) -> str:
    """Import one bounded tensor-container family through the single Q57 page authority."""
    identity_record = _identity_record(material)
    identity = digest_bytes(canonical_bytes(identity_record))
    operation_id = operation_id or f"import-{_content_hex(identity, identity)}"
    capacity_controller = _capacity_coordinator(
        cartridge, capacity_controller, operation_id
    )
    expected_artifacts = {item["path"]: item for item in identity_record["artifacts"]}
    if not isinstance(source, Mapping) or not source:
        _q57_reject(identity, f"canonical artifact paths must map to local {container_format} files")
    sources = []
    for artifact_path, local_path in source.items():
        if not isinstance(artifact_path, str) or not artifact_path or artifact_path != artifact_path.strip():
            _q57_reject(identity, f"every {container_format} source requires one canonical artifact path")
        try:
            sources.append((artifact_path, Path(local_path)))
        except TypeError:
            _q57_reject(identity, f"artifact {artifact_path!r} has no local filesystem path")
    sources = tuple(sorted(sources))
    if {artifact_path for artifact_path, _ in sources} != set(expected_artifacts):
        _reject(
            "artifacts",
            f"{container_format} source paths differ from the complete Q1 artifact set",
            identity,
        )
    cartridge = Path(cartridge)
    artifacts = []
    tensor_names = set()
    for artifact_path, path in sources:
        object_id = f"source:{artifact_path}"
        expected_digest = expected_artifacts[artifact_path]["digest"]
        source_hasher = artifact_hasher(expected_digest, object_id)
        try:
            with path.open("rb") as handle:
                data_start, data_size, metadata, tensors = parser(handle, object_id, source_hasher)
        except OSError as error:
            _q57_reject(
                object_id,
                f"{container_format} source is unavailable: {error}",
                "SOURCE_UNAVAILABLE",
            )
        names = {tensor[0] for tensor in tensors}
        if tensor_names & names:
            _q57_reject(object_id, f"{container_format} artifacts contain duplicate tensor names")
        tensor_names |= names
        artifacts.append((
            artifact_path, path, data_start, data_size, metadata, tensors,
            expected_digest.partition(":")[0], source_hasher,
        ))

    seen_pages = set()
    tensor_maps = []

    def unique_pages():
        for artifact_path, path, data_start, data_size, _, tensors, _, source_hasher in artifacts:
            object_id = f"source:{artifact_path}"
            try:
                handle = path.open("rb")
            except OSError as error:
                _q57_reject(
                    object_id,
                    f"{container_format} source is unavailable: {error}",
                    "SOURCE_UNAVAILABLE",
                )
            with handle:
                handle.seek(data_start)
                remaining = data_size
                page_digests = []
                while remaining:
                    payload = _read_exact(
                        handle,
                        min(PAGE_BYTES, remaining),
                        object_id,
                        f"{container_format} payload",
                    )
                    remaining -= len(payload)
                    source_hasher.update(payload)
                    page_digest = digest_bytes(payload)
                    page_digests.append(page_digest)
                    if page_digest not in seen_pages:
                        seen_pages.add(page_digest)
                        yield page_digest, payload
                for tensor_map in _tensor_maps(tensors, page_digests):
                    record = tensor_map.record()
                    record["codec"] = codec
                    tensor_maps.append(record)

    locations = _write_segments(
        cartridge,
        unique_pages(),
        capacity_controller=capacity_controller,
        operation_id=operation_id,
        boundary_id=f"{container_format}:segments",
    )
    observed_artifacts = [
        {
            "path": artifact_path,
            "size": data_start + data_size,
            "digest": f"{algorithm}:{source_hasher.hexdigest()}",
        }
        for artifact_path, _, data_start, data_size, _, _, algorithm, source_hasher in artifacts
    ]
    if observed_artifacts != identity_record["artifacts"]:
        _reject(
            "artifacts",
            f"{container_format} path, size, or digest differs from the supplied Q1 evidence",
            identity,
        )
    return _write_cartridge_root(
        cartridge,
        material,
        identity_record,
        [
            {"path": artifact_path, "format": container_format, "metadata": metadata}
            for artifact_path, _, _, _, metadata, _, _, _ in artifacts
        ],
        sorted(tensor_maps, key=lambda tensor_map: tensor_map["semantic_tensor_id"]),
        locations,
        capacity_controller=capacity_controller,
        operation_id=operation_id,
        boundary_id=f"{container_format}:root",
    )


def import_safetensors(
    source: Mapping[str, str | Path],
    cartridge: str | Path,
    material: IdentityTuple,
    *,
    capacity_controller: CapacityCoordinator | None = None,
    operation_id: str | None = None,
) -> str:
    """Import SafeTensors only when their bytes prove the supplied complete Q1 material."""

    return _import_tensor_containers(
        source,
        cartridge,
        material,
        container_format="safetensors",
        parser=_safetensors_header,
        codec="raw-little-endian",
        capacity_controller=capacity_controller,
        operation_id=operation_id,
    )


def import_gguf(
    source: Mapping[str, str | Path],
    cartridge: str | Path,
    material: IdentityTuple,
    *,
    capacity_controller: CapacityCoordinator | None = None,
    operation_id: str | None = None,
) -> str:
    """Import GGUF v2/v3 only when bounded metadata and every tensor range prove Q1."""

    return _import_tensor_containers(
        source,
        cartridge,
        material,
        container_format="gguf",
        parser=_gguf_header,
        codec="gguf-block",
        capacity_controller=capacity_controller,
        operation_id=operation_id,
    )


def adopt_safetensors(
    source: Mapping[str, int],
    cartridge: str | Path,
    material: IdentityTuple,
    *,
    capacity_controller: CapacityCoordinator | None = None,
    operation_id: str | None = None,
) -> str:
    """Adopt verified SafeTensors extents as immutable pages without a second parameter copy."""

    identity_record = _identity_record(material)
    identity = model_identity(material)
    expected = {item["path"]: item for item in identity_record["artifacts"]}
    if not isinstance(source, Mapping) or set(source) != set(expected):
        _q57_reject(identity, "adoption requires every canonical SafeTensors artifact exactly once")
    cartridge = Path(cartridge)
    operation_id = operation_id or f"adopt-{_content_hex(identity, identity)}"
    capacity_controller = _capacity_coordinator(
        cartridge, capacity_controller, operation_id
    )
    tensor_names = set()
    tensor_maps = []
    containers = []
    locations = {}
    observed = []

    class ContainerHasher:
        def __init__(self, expected_digest: str, object_id: str):
            self.source = artifact_hasher(expected_digest, object_id)
            self.segment = blake3()
            self.buffer = bytearray()
            self.pages = []
            self.offset = 0

        def update(self, payload: bytes) -> None:
            self.source.update(payload)
            self.segment.update(payload)
            self.buffer.extend(payload)
            while len(self.buffer) >= PAGE_BYTES:
                page = bytes(self.buffer[:PAGE_BYTES])
                del self.buffer[:PAGE_BYTES]
                self.pages.append((digest_bytes(page), self.offset, len(page)))
                self.offset += len(page)

        def finish(self) -> tuple[tuple[str, int, int], ...]:
            if self.buffer:
                page = bytes(self.buffer)
                self.pages.append((digest_bytes(page), self.offset, len(page)))
                self.offset += len(page)
                self.buffer.clear()
            return tuple(self.pages)

    for artifact_path, descriptor in sorted(source.items()):
        if not isinstance(artifact_path, str) or type(descriptor) is not int:
            _q57_reject(identity, "adopted artifacts require canonical paths and open descriptors")
        object_id = f"source:{artifact_path}"
        expected_digest = expected[artifact_path]["digest"]
        hashes = ContainerHasher(expected_digest, object_id)
        original_offset = None
        duplicate = None
        try:
            descriptor_stat = os.fstat(descriptor)
            size = descriptor_stat.st_size
            if not stat.S_ISREG(descriptor_stat.st_mode):
                _q57_reject(object_id, "adopted source descriptor is not a regular file")
            if size > ADOPTED_SEGMENT_BYTES:
                _q57_reject(
                    object_id,
                    "zero-copy adoption requires each SafeTensors shard to fit one 64 GiB adopted segment",
                    "MODEL_UNSUPPORTED",
                )
            original_offset = os.lseek(descriptor, 0, os.SEEK_CUR)
            duplicate = os.dup(descriptor)
            os.lseek(duplicate, 0, os.SEEK_SET)
            with os.fdopen(duplicate, "rb", closefd=True) as handle:
                duplicate = None
                if artifact_path.endswith(".json"):
                    data_start, data_size, metadata = 0, size, {}
                    tensors = (("asset." + artifact_path, "U8", (size,), 0, size),)
                elif artifact_path.endswith(".gguf"):
                    # Q52: an Ollama GGUF carries its settings, tokenizer and template in its header;
                    # the header is kept as one verified semantic asset beside the zero-copy tensors.
                    data_start, data_size, metadata, tensors = _gguf_header(handle, object_id, hashes)
                    if any(name.startswith(("asset.", "state.")) for name, *_ in tensors):
                        _q57_reject(object_id, "source tensor uses a reserved semantic-asset or runtime-state name")
                    tensors = (("asset." + artifact_path, "U8", (data_start,), -data_start, 0), *tensors)
                else:
                    data_start, data_size, metadata, tensors = _safetensors_header(
                        handle, object_id, hashes
                    )
                    if any(name.startswith(("asset.", "state.")) for name, *_ in tensors):
                        _q57_reject(object_id, "source tensor uses a reserved semantic-asset or runtime-state name")
                remaining = data_size
                while remaining:
                    payload = _read_exact(
                        handle, min(PAGE_BYTES, remaining), object_id, "SafeTensors payload"
                    )
                    hashes.update(payload)
                    remaining -= len(payload)
        except OSError as error:
            _q57_reject(object_id, f"SafeTensors source is unavailable: {error}", "SOURCE_UNAVAILABLE")
        finally:
            if duplicate is not None:
                os.close(duplicate)
            if original_offset is not None:
                try:
                    os.lseek(descriptor, original_offset, os.SEEK_SET)
                except OSError:
                    pass
        page_rows = hashes.finish()
        source_digest = f"{expected_digest.partition(':')[0]}:{hashes.source.hexdigest()}"
        observed.append({"path": artifact_path, "size": size, "digest": source_digest})
        if observed[-1] != expected[artifact_path]:
            _reject(
                "artifacts",
                "adopted SafeTensors bytes differ from the supplied Q1 evidence",
                identity,
            )
        names = {tensor[0] for tensor in tensors}
        if tensor_names & names:
            _q57_reject(object_id, "SafeTensors artifacts contain duplicate tensor names")
        tensor_names |= names
        segment_id = f"blake3:{hashes.segment.hexdigest()}"
        stage_conversion_extent(
            descriptor,
            cartridge,
            size,
            segment_id,
            object_id,
            capacity_controller=capacity_controller,
            operation_id=operation_id,
        )
        page_digests = [page_digest for page_digest, _, _ in page_rows]
        for page_digest, offset, length in page_rows:
            locations.setdefault(
                page_digest, PageLocation(page_digest, segment_id, offset, length)
            )
        for name, dtype, shape, start, end in tensors:
            spans = []
            cursor = data_start + start
            absolute_end = data_start + end
            while cursor < absolute_end:
                page_number, page_offset = divmod(cursor, PAGE_BYTES)
                length = min(absolute_end - cursor, page_rows[page_number][2] - page_offset)
                spans.append(TensorSpan(
                    page_digests[page_number], page_offset, length, cursor - data_start - start
                ))
                cursor += length
            tensor_maps.append(TensorMap(name, shape, dtype, tuple(spans)).record())
        containers.append({
            "path": artifact_path,
            "format": artifact_path.rpartition(".")[2] if artifact_path.endswith((".json", ".gguf")) else "safetensors",
            "metadata": metadata,
        })
    if observed != identity_record["artifacts"]:
        _reject("artifacts", "adopted artifact order differs from Q1 evidence", identity)
    return _write_cartridge_root(
        cartridge,
        material,
        identity_record,
        containers,
        sorted(tensor_maps, key=lambda item: item["semantic_tensor_id"]),
        tuple(sorted(locations.values(), key=lambda item: item.page_digest)),
        durable=True,
        capacity_controller=capacity_controller,
        operation_id=operation_id,
        boundary_id="adopt:root",
    )


def _derived_root_inputs(
    cartridge: str | Path,
    parent_root_digest: str,
    material: IdentityTuple,
    plans: tuple[dict, ...],
) -> tuple[Path, dict, dict, list[dict], tuple[PageLocation, ...]]:
    """Validate and normalize one derived-root request without writing a cartridge byte."""

    cartridge = Path(cartridge)
    parent = load_root(cartridge, parent_root_digest)
    identity_record = _identity_record(material)
    same_identity_plan = (
        material.revision_kind == parent["provenance"]["revision_kind"]
        and material.source_alias == parent["provenance"]["source_alias"]
        and material.requested_revision == parent["provenance"]["requested_revision"]
        and identity_record == parent["provenance"]["identity_material"]
        and model_identity(material) == parent["identity"]
    )
    child_revision = (
        identity_record["parent_ids"] == [parent["identity"]]
        and identity_record["artifacts"]
        == parent["provenance"]["identity_material"]["artifacts"]
    )
    if (
        material.revision_kind == "source"
        or not (same_identity_plan or child_revision)
    ):
        _q57_reject(
            parent_root_digest,
            "derived root must preserve one exact identity or name one exact artifact-preserving parent",
            "IDENTITY_MISMATCH",
        )
    if not isinstance(plans, tuple) or not plans or any(not isinstance(plan, dict) for plan in plans):
        _q57_reject(parent_root_digest, "derived root requires one or more canonical plan objects")
    try:
        canonical_plans = json.loads(canonical_bytes(list(plans)), object_pairs_hook=_unique_object)
    except (UnicodeDecodeError, json.JSONDecodeError, ValueError) as error:
        _q57_reject(parent_root_digest, f"derived plans are not canonical JSON: {error}")
    locations = tuple(sorted(
        _read_index(cartridge, parent_root_digest).values(),
        key=lambda item: item.page_digest,
    ))
    return cartridge, parent, identity_record, canonical_plans, locations


def derived_root_shape(
    cartridge: str | Path,
    parent_root_digest: str,
    material: IdentityTuple,
    plans: tuple[dict, ...],
) -> dict:
    """Return the exact root-and-index bytes required before one derived candidate write."""

    _, parent, identity_record, canonical_plans, locations = _derived_root_inputs(
        cartridge, parent_root_digest, material, plans
    )
    payload, root_digest = _cartridge_root_payload(
        material,
        identity_record,
        parent["provenance"]["containers"],
        parent["tensor_maps"],
        locations,
        canonical_plans,
        parent["deltas"],
    )
    return {
        "candidate_bytes": _capacity_sum(
            (len(payload), len(locations) * _INDEX_RECORD.size), root_digest
        ),
        "root_digest": root_digest,
    }


def derive_root(
    cartridge: str | Path,
    parent_root_digest: str,
    material: IdentityTuple,
    plans: tuple[dict, ...],
    *,
    capacity_controller: CapacityTransitionController | None = None,
    operation_id: str | None = None,
    additional_pages: tuple[PageLocation, ...] = (),
) -> str:
    """Publish one child revision or same-identity plan manifest over verified existing pages."""

    cartridge, parent, identity_record, canonical_plans, locations = _derived_root_inputs(
        cartridge, parent_root_digest, material, plans
    )
    if not isinstance(additional_pages, tuple) or any(not isinstance(page, PageLocation) for page in additional_pages):
        _q57_reject(parent_root_digest, "derived content pages require exact store locations", "INVALID_REQUEST")
    for page in additional_pages:
        _read_page(cartridge, page)
    maps = {row["semantic_tensor_id"]: row for row in parent["tensor_maps"]}
    existing = {page.page_digest for page in locations}
    for page in additional_pages:
        if page.page_digest not in existing:
            name = "state.compiled." + page.page_digest.split(":")[1]
            maps[name] = TensorMap(name, (page.length,), "U8", (TensorSpan(page.page_digest, 0, page.length, 0),)).record()
    locations = tuple(sorted({page.page_digest: page for page in (*locations, *additional_pages)}.values(), key=lambda page: page.page_digest))
    return _write_cartridge_root(
        cartridge,
        material,
        identity_record,
        parent["provenance"]["containers"],
        sorted(maps.values(), key=lambda row: row["semantic_tensor_id"]),
        locations,
        canonical_plans,
        parent["deltas"],
        durable=True,
        capacity_controller=capacity_controller,
        operation_id=operation_id,
    )


def _training_delta_records(
    parent: dict,
    parent_root_digest: str,
    kind: str,
    ordered_page_digests: list[str],
    manifest_digest: str,
) -> tuple[dict, list[dict], str]:
    if kind not in {"adapter", "certificate_recovery", "precision_correction", "replacement_pages"}:
        _q57_reject(parent_root_digest, "training delta kind is malformed", "INVALID_REQUEST")
    if not ordered_page_digests or len(ordered_page_digests) != len(set(ordered_page_digests)):
        _q57_reject(
            parent_root_digest,
            "one training delta requires unique ordered page identities",
            "INVALID_REQUEST",
        )
    for page_digest in ordered_page_digests:
        _content_hex(page_digest, parent_root_digest)
    _content_hex(manifest_digest, parent_root_digest)
    body = {
        "kind": kind,
        "base_identity": parent["identity"],
        "ordered_page_digests": ordered_page_digests,
        "manifest_digest": manifest_digest,
    }
    delta = {"delta_id": digest_bytes(canonical_bytes(body)), **body}
    deltas = [*parent["deltas"], delta]
    expected_transform = digest_bytes(canonical_bytes(deltas))
    return delta, deltas, expected_transform


def _write_training_delta_root(
    cartridge: Path,
    parent_root_digest: str,
    parent: dict,
    material: IdentityTuple,
    additions: tuple[PageLocation, ...],
    deltas: list[dict],
    expected_transform: str,
    *,
    durable: bool,
    capacity_controller: CapacityTransitionController | None = None,
    operation_id: str | None = None,
    boundary_id: str | None = None,
) -> str:
    identity_record = _identity_record(material)
    if (
        material.revision_kind != "tuned"
        or identity_record["parent_ids"] != [parent["identity"]]
        or identity_record["artifacts"]
        != parent["provenance"]["identity_material"]["artifacts"]
        or identity_record["transform_manifest_digest"] != expected_transform
    ):
        _q57_reject(
            parent_root_digest,
            "training delta child identity does not bind its parent, source bytes, and ordered deltas",
            "IDENTITY_MISMATCH",
        )
    current = _read_index(cartridge, parent_root_digest)
    if (
        not isinstance(additions, tuple)
        or not additions
        or any(not isinstance(location, PageLocation) for location in additions)
        or len({location.page_digest for location in additions}) != len(additions)
    ):
        _q57_reject(parent_root_digest, "staged training page locations are malformed", "INVALID_REQUEST")
    for location in additions:
        _read_page(cartridge, location)
    locations = {**current, **{location.page_digest: location for location in additions}}
    return _write_cartridge_root(
        cartridge,
        material,
        identity_record,
        parent["provenance"]["containers"],
        parent["tensor_maps"],
        tuple(sorted(locations.values(), key=lambda location: location.page_digest)),
        parent["plans"],
        deltas,
        durable=durable,
        capacity_controller=capacity_controller,
        operation_id=operation_id,
        boundary_id=boundary_id,
    )


def append_training_delta(
    cartridge: str | Path,
    parent_root_digest: str,
    material: IdentityTuple,
    kind: str,
    pages: tuple[bytes, ...],
    manifest_digest: str,
    *,
    capacity_controller: CapacityCoordinator | None = None,
    operation_id: str | None = None,
) -> str:
    """Append ordered immutable delta pages and publish one derived logical root."""

    cartridge = Path(cartridge)
    operation_id = operation_id or f"training-delta-{uuid.uuid4().hex}"
    capacity_controller = _capacity_coordinator(
        cartridge, capacity_controller, operation_id
    )
    parent = load_root(cartridge, parent_root_digest)
    if (
        not isinstance(pages, tuple)
        or not pages
        or any(not isinstance(page, bytes) or not 0 < len(page) <= PAGE_BYTES for page in pages)
    ):
        _q57_reject(parent_root_digest, "training delta pages are malformed", "INVALID_REQUEST")
    ordered_page_digests = [digest_bytes(page) for page in pages]
    _, deltas, expected_transform = _training_delta_records(
        parent, parent_root_digest, kind, ordered_page_digests, manifest_digest
    )
    additions = _write_segments(
        cartridge,
        zip(ordered_page_digests, pages, strict=True),
        capacity_controller=capacity_controller,
        operation_id=operation_id,
        boundary_id="training-delta:segments",
    )
    return _write_training_delta_root(
        cartridge,
        parent_root_digest,
        parent,
        material,
        additions,
        deltas,
        expected_transform,
        durable=False,
        capacity_controller=capacity_controller,
        operation_id=operation_id,
        boundary_id="training-delta:root",
    )


def append_staged_training_delta(
    cartridge: str | Path,
    parent_root_digest: str,
    kind: str,
    pages: tuple[PageLocation, ...],
    manifest_digest: str,
    *,
    capacity_controller: CapacityTransitionController | None = None,
    operation_id: str | None = None,
) -> str:
    """Bind durable staged pages into one non-callable direct child of the frozen parent."""

    cartridge = Path(cartridge)
    parent = load_root(cartridge, parent_root_digest)
    if (
        not isinstance(pages, tuple)
        or not pages
        or any(not isinstance(location, PageLocation) for location in pages)
    ):
        _q57_reject(
            parent_root_digest,
            "staged training pages require one nonempty PageLocation tuple",
            "INVALID_REQUEST",
        )
    ordered_page_digests = [location.page_digest for location in pages]
    _, deltas, expected_transform = _training_delta_records(
        parent, parent_root_digest, kind, ordered_page_digests, manifest_digest
    )
    material, _ = _material_from_provenance(parent["provenance"], parent_root_digest)
    child_material = replace(
        material,
        revision_kind="tuned",
        parent_ids=(parent["identity"],),
        transform_manifest_digest=expected_transform,
    )
    return _write_training_delta_root(
        cartridge,
        parent_root_digest,
        parent,
        child_material,
        pages,
        deltas,
        expected_transform,
        durable=True,
        capacity_controller=capacity_controller,
        operation_id=operation_id,
    )


def training_delta_shape(
    cartridge: str | Path,
    parent_root_digest: str,
    kind: str,
    pages: tuple[PageLocation, ...],
    manifest_digest: str,
) -> dict[str, int | str]:
    """Return exact root-and-index bytes before binding already staged training pages."""

    cartridge = Path(cartridge)
    parent = load_root(cartridge, parent_root_digest)
    if (
        not isinstance(pages, tuple)
        or not pages
        or any(not isinstance(location, PageLocation) for location in pages)
    ):
        _q57_reject(
            parent_root_digest,
            "staged training pages require one nonempty PageLocation tuple",
            "INVALID_REQUEST",
        )
    ordered_page_digests = [location.page_digest for location in pages]
    _, deltas, expected_transform = _training_delta_records(
        parent, parent_root_digest, kind, ordered_page_digests, manifest_digest
    )
    material, _ = _material_from_provenance(parent["provenance"], parent_root_digest)
    child_material = replace(
        material,
        revision_kind="tuned",
        parent_ids=(parent["identity"],),
        transform_manifest_digest=expected_transform,
    )
    current = _read_index(cartridge, parent_root_digest)
    for location in pages:
        _read_page(cartridge, location)
    locations = tuple(sorted(
        {**current, **{location.page_digest: location for location in pages}}.values(),
        key=lambda location: location.page_digest,
    ))
    payload, root_digest = _cartridge_root_payload(
        child_material,
        _identity_record(child_material),
        parent["provenance"]["containers"],
        parent["tensor_maps"],
        locations,
        parent["plans"],
        deltas,
    )
    return {
        "root_bytes": len(payload),
        "index_bytes": len(locations) * _INDEX_RECORD.size,
        "root_digest": root_digest,
    }


def read_training_delta(
    cartridge: str | Path, root_digest: str, delta_id: str
) -> tuple[bytes, ...]:
    """Resolve one ordered Q57 training delta from its verified immutable page identities."""

    cartridge = Path(cartridge)
    root = load_root(cartridge, root_digest)
    matches = [delta for delta in root["deltas"] if delta["delta_id"] == delta_id]
    if len(matches) != 1:
        _q57_reject(root_digest, f"training delta {delta_id!r} is absent or duplicated")
    locations = _read_index(cartridge, root_digest)
    return tuple(_read_page(cartridge, locations[page]) for page in matches[0]["ordered_page_digests"])


def _physical_ranges(descriptor: int, size: int, object_id: str) -> list[tuple[int, int]]:
    """Return Darwin device extents, excluding sparse holes, for exact Q4 accounting."""

    ranges = []
    offset = 0
    while offset < size:
        try:
            reply = fcntl.fcntl(
                descriptor,
                _F_LOG2PHYS_EXT,
                _LOG2PHYS.pack(0, size - offset, offset),
            )
            _, contiguous, device_offset = _LOG2PHYS.unpack(reply)
        except (OSError, struct.error) as error:
            _q57_reject(
                object_id,
                f"physical extent instrumentation is unavailable: {error}",
                "DURABILITY_UNSUPPORTED",
            )
        length = min(contiguous, size - offset)
        if length <= 0:
            _q57_reject(
                object_id,
                "physical extent instrumentation returned no forward progress",
                "DURABILITY_UNSUPPORTED",
            )
        if device_offset >= 0:
            ranges.append((device_offset, device_offset + length))
        offset += length
    return ranges


def _range_union_bytes(ranges: list[tuple[int, int]]) -> int:
    total = 0
    end = -1
    for start, stop in sorted(ranges):
        if start >= end:
            total += stop - start
        elif stop > end:
            total += stop - end
        end = max(end, stop)
    return total


def measure_extent_footprint(
    source_descriptors: tuple[int, ...],
    target_descriptors: tuple[int, ...],
    object_id: str,
) -> dict:
    """Measure exact logical and Darwin physical extents for one Q4 conversion instant."""

    if (
        not isinstance(source_descriptors, tuple)
        or not source_descriptors
        or not isinstance(target_descriptors, tuple)
        or not target_descriptors
        or any(type(descriptor) is not int for descriptor in (*source_descriptors, *target_descriptors))
    ):
        _q57_reject(object_id, "Q4 measurement requires nonempty descriptor tuples", "INVALID_REQUEST")
    groups = []
    device = None
    for label, descriptors in (
        ("source", source_descriptors),
        ("target", target_descriptors),
    ):
        logical_bytes = 0
        ranges = []
        for descriptor in descriptors:
            try:
                observed = os.fstat(descriptor)
            except OSError as error:
                _q57_reject(
                    object_id,
                    f"Q4 {label} descriptor is unavailable: {error}",
                    "SOURCE_UNAVAILABLE" if label == "source" else "PAGE_CORRUPT",
                )
            if (
                not stat.S_ISREG(observed.st_mode)
                or (device is not None and observed.st_dev != device)
            ):
                _q57_reject(object_id, f"Q4 {label} extent is not one regular same-device file")
            device = observed.st_dev
            logical_bytes += observed.st_size
            ranges.extend(_physical_ranges(descriptor, observed.st_size, object_id))
        groups.append((logical_bytes, ranges))
    source_bytes, source_ranges = groups[0]
    target_bytes, target_ranges = groups[1]
    source_allocated = _range_union_bytes(source_ranges)
    target_allocated = _range_union_bytes(target_ranges)
    peak_allocated = _range_union_bytes([*source_ranges, *target_ranges])
    return {
        "source_extent_bytes": source_bytes,
        "target_extent_bytes": target_bytes,
        "source_allocated_bytes": source_allocated,
        "target_allocated_bytes": target_allocated,
        "shared_allocated_bytes": source_allocated + target_allocated - peak_allocated,
        "allocated_peak_bytes": peak_allocated,
    }


def extent_footprint(
    cartridge: str | Path,
    root_digest: str,
    source_descriptors: Mapping[str, int],
) -> dict:
    """Measure source, target, shared, and peak physical parameter extents for Q4."""

    cartridge = Path(cartridge)
    root = load_root(cartridge, root_digest)
    artifacts = root["provenance"]["identity_material"]["artifacts"]
    if not isinstance(source_descriptors, Mapping) or set(source_descriptors) != {
        artifact["path"] for artifact in artifacts
    }:
        _q57_reject(root_digest, "Q4 instrumentation requires every source descriptor exactly once")
    source_fds = []
    for artifact in artifacts:
        descriptor = source_descriptors[artifact["path"]]
        if type(descriptor) is not int:
            _q57_reject(root_digest, "Q4 source descriptors must be open integers")
        try:
            observed = os.fstat(descriptor)
        except OSError as error:
            _q57_reject(
                artifact["path"], f"Q4 source descriptor is unavailable: {error}", "SOURCE_UNAVAILABLE"
            )
        if (
            not stat.S_ISREG(observed.st_mode)
            or observed.st_size != artifact["size"]
        ):
            _q57_reject(artifact["path"], "Q4 source extent shape changed")
        source_fds.append(descriptor)

    target_fds = []
    segment_ids = sorted({
        location.segment_id for location in _read_index(cartridge, root_digest).values()
    })
    try:
        for segment_id in segment_ids:
            path = cartridge / "segments" / _content_hex(segment_id, segment_id)
            target_fds.append(os.open(path, os.O_RDONLY))
        return measure_extent_footprint(tuple(source_fds), tuple(target_fds), root_digest)
    except OSError as error:
        _q57_reject(root_digest, f"Q4 target segment is unavailable: {error}", "PAGE_CORRUPT")
    finally:
        for descriptor in target_fds:
            os.close(descriptor)


def page_locations(cartridge: str | Path, root_digest: str) -> tuple[PageLocation, ...]:
    """Return the sorted physical layout for one verified logical root."""

    load_root(cartridge, root_digest)
    return tuple(_read_index(Path(cartridge), root_digest).values())


def stage_training_pages(
    cartridge: str | Path,
    pages,
    *,
    capacity_controller: CapacityCoordinator | None = None,
    operation_id: str | None = None,
    boundary_id: str = "training-pages",
) -> tuple[PageLocation, ...]:
    """Durably stage unique Q23 training pages without making them callable."""

    if isinstance(pages, (bytes, bytearray, memoryview)):
        _q57_reject("training-pages", "training pages require an iterable of byte pages", "INVALID_REQUEST")
    try:
        iterator = iter(pages)
    except TypeError:
        _q57_reject("training-pages", "training pages require an iterable", "INVALID_REQUEST")
    seen = set()

    def unique_pages():
        for payload in iterator:
            if not isinstance(payload, bytes) or not 0 < len(payload) <= PAGE_BYTES:
                _q57_reject(
                    "training-pages",
                    "each staged training page must contain at most 4 MiB",
                    "INVALID_REQUEST",
                )
            page_digest = digest_bytes(payload)
            if page_digest not in seen:
                seen.add(page_digest)
                yield page_digest, payload

    cartridge = Path(cartridge)
    operation_id = operation_id or f"training-pages-{uuid.uuid4().hex}"
    capacity_controller = _capacity_coordinator(
        cartridge, capacity_controller, operation_id
    )
    locations = _write_segments(
        cartridge,
        unique_pages(),
        capacity_controller=capacity_controller,
        operation_id=operation_id,
        boundary_id=boundary_id,
    )
    if not locations:
        _q57_reject("training-pages", "at least one training page is required", "INVALID_REQUEST")
    segments = cartridge / "segments"
    for segment_id in sorted({location.segment_id for location in locations}):
        _fullsync_file(segments / _content_hex(segment_id, segment_id), f"training-page:{segment_id}")
    _sync_directory(segments, "training-pages")
    for location in locations:
        _read_page(cartridge, location)
    return locations


def read_training_page(
    cartridge: str | Path, root_digest: str, page_digest: str
) -> bytes:
    """Read one Q23 training page only through a verified root and physical index."""

    cartridge = Path(cartridge)
    _content_hex(page_digest, root_digest)
    load_root(cartridge, root_digest)
    locations = _read_index(cartridge, root_digest)
    if page_digest not in locations:
        _q57_reject(
            page_digest,
            "training page is absent from the verified root",
            "PAGE_CORRUPT",
        )
    return _read_page(cartridge, locations[page_digest], root_digest)


def page_index_byte_count(cartridge: str | Path, root_digest: str) -> int:
    """Return the verified fixed-record index length without exposing its private encoding."""

    load_root(cartridge, root_digest)
    return len(_read_index(Path(cartridge), root_digest)) * _INDEX_RECORD.size


def repack_segments(
    cartridge: str | Path,
    root_digest: str,
    ordered_page_digests: tuple[str, ...],
    *,
    capacity_controller: CapacityCoordinator | None = None,
    operation_id: str | None = None,
) -> str:
    """Rewrite every required page in a new physical order without changing the logical root."""

    cartridge = Path(cartridge)
    operation_id = operation_id or f"repack-{_content_hex(root_digest, root_digest)}"
    capacity_controller = _capacity_coordinator(
        cartridge, capacity_controller, operation_id
    )
    root = load_root(cartridge, root_digest)
    current = _read_index(cartridge, root_digest)
    required = _root_page_digests(root)
    order = tuple(ordered_page_digests)
    if len(order) != len(set(order)) or set(order) != required or set(current) != required:
        _q57_reject(root_digest, "repack order must contain every required page exactly once", "INVALID_REQUEST")
    locations = _write_segments(
        cartridge,
        ((page_digest, _read_page(cartridge, current[page_digest])) for page_digest in order),
        capacity_controller=capacity_controller,
        operation_id=operation_id,
        boundary_id="repack:segments",
    )
    _write_index(
        cartridge,
        root_digest,
        locations,
        capacity_controller=capacity_controller,
        operation_id=operation_id,
        boundary_id=f"repack:{_content_hex(root_digest, root_digest)}:index",
    )
    return root_digest


def read_tensor(cartridge: str | Path, root_digest: str, semantic_tensor_id: str,
                *, offset: int = 0, length: int | None = None) -> bytes:
    """Resolve verified Q57 spans for one tensor or one bounded byte interval."""
    cartridge = Path(cartridge)
    root = load_root(cartridge, root_digest)
    matches = [row for row in root["tensor_maps"] if row["semantic_tensor_id"] == semantic_tensor_id]
    if len(matches) != 1:
        _q57_reject(root_digest, f"semantic tensor {semantic_tensor_id!r} is absent or duplicated")
    spans = matches[0]["spans"]
    size = sum(span["length"] for span in spans)
    if type(offset) is not int:
        _q57_reject(root_digest, "tensor byte offset must be an integer", "INVALID_REQUEST")
    length = size-offset if length is None else length
    if type(length) is not int or offset < 0 or length < 0 or offset+length > size:
        _q57_reject(root_digest, "tensor byte interval is outside its verified span map", "INVALID_REQUEST")
    locations = _read_index(cartridge, root_digest)
    output = bytearray()
    for span in spans:
        start = max(offset, span["tensor_offset"])
        end = min(offset+length, span["tensor_offset"]+span["length"])
        if end <= start:
            continue
        if start != offset+len(output) or span["page_digest"] not in locations:
            _q57_reject(root_digest, "tensor interval has a discontinuous or absent span")
        page = _read_page(cartridge, locations[span["page_digest"]], root_digest, (semantic_tensor_id, start, end))
        source = span["offset"] + start-span["tensor_offset"]
        if source+end-start > len(page):
            _q57_reject(root_digest, "tensor interval exceeds its verified content page")
        output.extend(page[source:source+end-start])
    if len(output) != length:
        _q57_reject(root_digest, "tensor interval has incomplete source coverage")
    return bytes(output)


_EXPORT_PLAN_FIELDS = frozenset({
    "version", "source_root", "source_identity", "target_schema", "mode",
    "semantic_binding", "delta_id", "adapter_rank", "adapter_scale",
})
_MANIFEST_EXPORT_PLAN_FIELDS = _EXPORT_PLAN_FIELDS | {"plan_id", "artifact_size"}
_SEALED_EXPORT_PLAN_FIELDS = _MANIFEST_EXPORT_PLAN_FIELDS | {"transition_bytes"}
_EXPORT_TARGETS = frozenset(EXPORT_TARGETS)
_EXPORT_MANIFEST_FIELDS = frozenset({
    "export_id", "plan", "artifact", "artifact_role", "parameter_authority",
    "semantic_manifest", "artifact_semantics", "exported_revision", "source_revision",
})
_EXPORT_SEMANTIC_FIELDS = frozenset({
    "version", "source_identity", "graph", "semantic_assets", "precision",
    "tensor_contracts", "ordered_deltas",
})
_EXPORT_ARTIFACT_SEMANTIC_FIELDS = frozenset({
    "version", "source_identity", "graph", "semantic_assets", "precision",
    "tensor_contracts", "ordered_deltas",
})
_GGUF_EXPORT_TYPES = {
    dtype: type_id for type_id, (dtype, _, _) in _GGUF_TENSOR_TYPES.items()
}
_MERGED_EXPORT_PRECISION = "float32-merged-adapter-v1"


def _export_semantic_manifest(
    cartridge: Path, root_digest: str, root: dict
) -> dict:
    """Bind logical tensor values without exposing physical page placement."""

    material = root["provenance"]["identity_material"]
    return {
        "version": "q10-export-semantics-v1",
        "source_identity": root["identity"],
        "graph": {
            "architecture": material["architecture"],
            "operators": root["operators"],
            "plans": root["plans"],
        },
        "semantic_assets": root["semantic_assets"],
        "precision": material["precision_scheme"],
        "tensor_contracts": [
            {
                "semantic_tensor_id": tensor["semantic_tensor_id"],
                "dtype": tensor["dtype"],
                "shape": tensor["shape"],
                "value_digest": _tensor_value_digest(cartridge, root_digest, tensor),
            }
            for tensor in root["tensor_maps"]
        ],
        "ordered_deltas": root["deltas"],
    }


def _tensor_value_digest(cartridge: Path, root_digest: str, tensor: dict) -> str:
    """Digest one logical tensor through page-bounded reads."""

    hasher = blake3()
    for payload in _tensor_chunks(cartridge, root_digest, tensor):
        hasher.update(payload)
    return f"blake3:{hasher.hexdigest()}"


def export_semantic_manifest(
    cartridge: str | Path, root_digest: str
) -> dict:
    """Return the portable Q10/Q26 sidecar only from one verified immutable root."""

    cartridge = Path(cartridge)
    return _export_semantic_manifest(
        cartridge, root_digest, load_root(cartridge, root_digest)
    )


def export_semantic_binding(cartridge: str | Path, root_digest: str) -> str:
    """Digest every graph, semantic asset, precision, tensor, and ordered-delta input."""

    cartridge = Path(cartridge)
    return digest_bytes(canonical_bytes(
        export_semantic_manifest(cartridge, root_digest)
    ))


def _adapter_export_material(
    cartridge: str | Path, root_digest: str
) -> tuple[dict, dict, dict]:
    """Load the protected adapter fields shared by portable and merged export."""

    cartridge = Path(cartridge)
    root = load_root(cartridge, root_digest)
    if not root["deltas"] or root["deltas"][-1]["kind"] != "adapter":
        _q57_reject(root_digest, "adapter export requires one terminal adapter delta", "MODEL_UNSUPPORTED")
    delta = root["deltas"][-1]
    try:
        payload = read_training_page(cartridge, root_digest, delta["manifest_digest"])
        manifest = json.loads(payload, object_pairs_hook=_unique_object)
    except (UnicodeDecodeError, json.JSONDecodeError, ValueError) as error:
        _q57_reject(root_digest, f"adapter manifest is malformed: {error}")
    if canonical_bytes(manifest) != payload or not isinstance(manifest, dict):
        _q57_reject(root_digest, "adapter manifest is not exact canonical content")
    rank = manifest.get("adapter_rank")
    scale = manifest.get("adapter_scale")
    base_rows = manifest.get("base_pages")
    delta_rows = manifest.get("delta_pages")
    if (
        manifest.get("format") != "cassette-training-v1"
        or manifest.get("tier") != "A"
        or manifest.get("parent_root") is None
        or manifest.get("parent_identity") != delta["base_identity"]
        or type(rank) is not int
        or rank <= 0
        or not isinstance(scale, str)
        or not isinstance(base_rows, list)
        or not isinstance(delta_rows, list)
        or not base_rows
        or len(base_rows) != len(delta_rows)
        or len(base_rows) > 256
    ):
        _q57_reject(root_digest, "adapter export cannot preserve an absent rank or scale", "MODEL_UNSUPPORTED")
    parent = load_root(cartridge, manifest["parent_root"])
    if (
        root["parents"] != [parent["identity"]]
        or parent["identity"] != delta["base_identity"]
        or delta["manifest_digest"] not in delta["ordered_page_digests"]
        or any(
            not isinstance(row, dict)
            or set(row) != {"parameter_id", "page_digest"}
            or row["page_digest"] not in delta["ordered_page_digests"]
            for row in delta_rows
        )
    ):
        _q57_reject(root_digest, "adapter export is detached from its direct parent or ordered pages")
    return root, delta, manifest


def adapter_export_fields(cartridge: str | Path, root_digest: str) -> tuple[str, int, str]:
    """Return the verified ordered adapter identity, rank, and scale required by Q26."""

    _, delta, manifest = _adapter_export_material(cartridge, root_digest)
    rank = manifest["adapter_rank"]
    scale = manifest["adapter_scale"]
    return delta["delta_id"], rank, scale


def _merged_tensor_specs(cartridge: Path, root_digest: str, root: dict) -> dict[str, dict]:
    """Describe the exact bounded tensors eligible for generated adapter merging."""

    observed_root, _, manifest = _adapter_export_material(cartridge, root_digest)
    parent = load_root(cartridge, manifest["parent_root"])
    if (
        observed_root != root
        or len(root["deltas"]) != 1
        or parent["deltas"]
        or manifest["adapter_rank"] != 1
        or manifest["adapter_scale"] != "1"
        or manifest.get("delta_precision") not in {"BF16", "FP32"}
    ):
        _q57_reject(
            root_digest,
            "merged export requires one direct rank-one adapter over an undeltaed parent",
            "MODEL_UNSUPPORTED",
        )
    tensor_maps = {
        tensor["semantic_tensor_id"]: tensor for tensor in root["tensor_maps"]
    }
    specs = {}
    for base, delta in zip(manifest["base_pages"], manifest["delta_pages"], strict=True):
        if (
            not isinstance(base, dict)
            or set(base) != {
                "parameter_id", "tensor_id", "page_digest", "tensor_digest", "dtype",
                "shape", "offset", "length", "codec",
            }
            or base["parameter_id"] != delta["parameter_id"]
            or base["dtype"] != "I8"
            or base["shape"] != [2, 3]
            or base["length"] != 6
            or base["tensor_id"] in specs
        ):
            _q57_reject(root_digest, "adapter merge tuple is malformed or duplicated")
        tensor = tensor_maps.get(base["tensor_id"])
        if (
            tensor is None
            or tensor["dtype"] != "I8"
            or tensor["shape"] != [2, 3]
            or tensor["spans"] != [{
                "page_digest": base["page_digest"],
                "offset": base["offset"],
                "length": 6,
                "tensor_offset": 0,
            }]
        ):
            _q57_reject(root_digest, "adapter merge tuple differs from its source tensor")
        specs[base["tensor_id"]] = {
            "semantic_tensor_id": base["tensor_id"],
            "dtype": "F32",
            "shape": [2, 3],
            "length": 24,
        }
    return specs


def _tensor_chunks(cartridge: Path, root_digest: str, tensor: dict):
    """Yield one tensor through verified canonical page spans without assembling it."""

    locations = _read_index(cartridge, root_digest)
    cursor = 0
    for span in tensor["spans"]:
        if span["tensor_offset"] != cursor or span["page_digest"] not in locations:
            _q57_reject(root_digest, f"tensor {tensor['semantic_tensor_id']!r} has a discontinuous span map")
        page = _read_page(cartridge, locations[span["page_digest"]])
        end = span["offset"] + span["length"]
        if end > len(page):
            _q57_reject(root_digest, f"tensor {tensor['semantic_tensor_id']!r} exceeds its content page")
        payload = page[span["offset"]:end]
        cursor += len(payload)
        yield payload


def _export_sidecar(plan: dict) -> str:
    return canonical_bytes({
        "plan_id": plan["plan_id"],
        "semantic_binding": plan["semantic_binding"],
        "source_identity": plan["source_identity"],
        "target_schema": plan["target_schema"],
    }).decode()


def _full_export_rows(cartridge: Path, root: dict, plan: dict) -> list[tuple]:
    merged = (
        _merged_tensor_specs(cartridge, plan["source_root"], root)
        if plan["mode"] == "merged"
        else {}
    )
    rows = []
    for tensor in sorted(root["tensor_maps"], key=lambda row: row["semantic_tensor_id"]):
        tensor_id = tensor["semantic_tensor_id"]
        if tensor_id in merged:
            spec = merged[tensor_id]
            rows.append(("merged", tensor_id, spec["dtype"], spec["shape"], spec["length"]))
        else:
            rows.append((
                "tensor",
                tensor,
                tensor["dtype"],
                tensor["shape"],
                sum(span["length"] for span in tensor["spans"]),
            ))
    if set(merged) != {
        value if kind == "merged" else value["semantic_tensor_id"]
        for kind, value, _, _, _ in rows
        if kind == "merged"
    }:
        _q57_reject(plan["source_root"], "merged export omitted one trained tensor")
    return rows


def _artifact_contract_template(cartridge: Path, root: dict, plan: dict) -> list[dict]:
    source = {
        row["semantic_tensor_id"]: row
        for row in _export_semantic_manifest(cartridge, plan["source_root"], root)["tensor_contracts"]
    }
    contracts = []
    for kind, value, dtype, shape, _ in _full_export_rows(cartridge, root, plan):
        tensor_id = value if kind == "merged" else value["semantic_tensor_id"]
        contracts.append({
            "semantic_tensor_id": tensor_id,
            "dtype": dtype,
            "shape": shape,
            "value_digest": (
                "blake3:" + "0" * 64
                if kind == "merged"
                else source[tensor_id]["value_digest"]
            ),
        })
    return contracts


def _artifact_semantics(root: dict, plan: dict, tensor_contracts: list[dict]) -> dict | None:
    if plan["mode"] == "adapter":
        return None
    source_record = root["provenance"]["identity_material"]
    return {
        "version": "q10-export-artifact-semantics-v1",
        "source_identity": root["identity"],
        "graph": {
            "architecture": source_record["architecture"],
            "operators": root["operators"],
            "plans": [],
        },
        "semantic_assets": root["semantic_assets"],
        "precision": (
            _MERGED_EXPORT_PRECISION
            if plan["mode"] == "merged"
            else source_record["precision_scheme"]
        ),
        "tensor_contracts": tensor_contracts,
        "ordered_deltas": [],
    }


def _safetensors_export_layout(
    cartridge: Path,
    root: dict,
    plan: dict,
    locations: dict[str, PageLocation],
) -> dict:
    metadata = {
        "cassette.export.v1": _export_sidecar(plan),
    }
    header: dict[str, object] = {"__metadata__": metadata}
    rows = []
    cursor = 0
    if plan["mode"] in {"full", "merged"}:
        for kind, value, dtype, shape, length in _full_export_rows(cartridge, root, plan):
            tensor_id = value if kind == "merged" else value["semantic_tensor_id"]
            header[tensor_id] = {
                "dtype": dtype,
                "shape": shape,
                "data_offsets": [cursor, cursor + length],
            }
            rows.append((kind, value, cursor, length))
            cursor += length
    else:
        delta = root["deltas"][-1]
        for ordinal, page_digest in enumerate(delta["ordered_page_digests"]):
            location = locations[page_digest]
            name = f"delta.{ordinal:08d}"
            header[name] = {
                "dtype": "U8",
                "shape": [location.length],
                "data_offsets": [cursor, cursor + location.length],
            }
            rows.append(("page", page_digest, cursor, location.length))
            cursor += location.length
    encoded = canonical_bytes(header)
    encoded += b" " * (-len(encoded) % 8)
    prefix = len(encoded).to_bytes(8, "little") + encoded
    return {"prefix": prefix, "rows": rows, "artifact_size": len(prefix) + cursor}


def _gguf_string(value: str) -> bytes:
    payload = value.encode("utf-8")
    return struct.pack("<Q", len(payload)) + payload


def _gguf_export_layout(cartridge: Path, root: dict, plan: dict) -> dict:
    tensors = _full_export_rows(cartridge, root, plan)
    metadata = (
        ("cassette.export.v1", 8, _gguf_string(_export_sidecar(plan))),
        ("general.alignment", 4, struct.pack("<I", 32)),
    )
    offsets = []
    cursor = 0
    for kind, value, dtype, shape, length in tensors:
        cursor += (-cursor) % 32
        offsets.append((kind, value, dtype, shape, cursor, length))
        cursor += length
    header = bytearray(b"GGUF" + struct.pack("<IQQ", 3, len(tensors), len(metadata)))
    for key, kind, value in metadata:
        header.extend(_gguf_string(key))
        header.extend(struct.pack("<I", kind))
        header.extend(value)
    for kind, value, dtype, shape, offset, _ in offsets:
        tensor_id = value if kind == "merged" else value["semantic_tensor_id"]
        header.extend(_gguf_string(tensor_id))
        header.extend(struct.pack("<I", len(shape)))
        for dimension in reversed(shape):
            header.extend(struct.pack("<Q", dimension))
        header.extend(struct.pack("<IQ", _GGUF_EXPORT_TYPES[dtype], offset))
    header.extend(b"\0" * (-len(header) % 32))
    return {
        "prefix": bytes(header),
        "rows": [
            (kind, value, offset, length)
            for kind, value, _, _, offset, length in offsets
        ],
        "artifact_size": len(header) + cursor,
    }


def export_shape(cartridge: str | Path, plan_body: Mapping[str, object]) -> dict:
    """Seal one export plan and report its largest exact next transition, not its total."""

    if not isinstance(plan_body, Mapping) or set(plan_body) != _EXPORT_PLAN_FIELDS:
        _q57_reject("export:plan", "export plan has an incorrect field set", "INVALID_REQUEST")
    try:
        body = json.loads(
            canonical_bytes(dict(plan_body)), object_pairs_hook=_unique_object
        )
    except (OverflowError, TypeError, ValueError) as error:
        _q57_reject(
            "export:plan", f"export plan is not bounded canonical JSON: {error}", "INVALID_REQUEST"
        )
    if body["version"] != "q26-export-v1" or body["target_schema"] not in _EXPORT_TARGETS:
        _q57_reject("export:plan", "export plan version or target schema is unsupported", "INVALID_REQUEST")
    root = load_root(cartridge, body["source_root"])
    if body["source_identity"] != root["identity"]:
        _q57_reject(body["source_root"], "export plan names another source identity", "IDENTITY_MISMATCH")
    if body["semantic_binding"] != export_semantic_binding(cartridge, body["source_root"]):
        _q57_reject(body["source_root"], "export plan drops or changes a bound model semantic", "IDENTITY_MISMATCH")
    full = body["mode"] in {"full", "merged"}
    adapter = body["mode"] == "adapter"
    if not (full or adapter) or adapter != (body["target_schema"] == "adapter-safetensors-v1"):
        _q57_reject(body["source_root"], "export mode disagrees with its target schema", "INVALID_REQUEST")
    if body["mode"] == "full" and (
        body["delta_id"] is not None
        or body["adapter_rank"] is not None
        or body["adapter_scale"] is not None
    ):
        _q57_reject(body["source_root"], "full export carries adapter-only fields", "INVALID_REQUEST")
    if body["mode"] in {"adapter", "merged"} and (
        (body["delta_id"], body["adapter_rank"], body["adapter_scale"])
        != adapter_export_fields(cartridge, body["source_root"])
    ):
        _q57_reject(body["source_root"], "adapter export or merge is detached from its ordered delta", "IDENTITY_MISMATCH")
    tensor_rows = _full_export_rows(Path(cartridge), root, body) if full else []
    if body["target_schema"] == "safetensors-v1" and any(
        dtype not in _SAFETENSORS_DTYPE_BITS for _, _, dtype, _, _ in tensor_rows
    ):
        _q57_reject(body["source_root"], "SafeTensors target cannot represent one or more dtypes", "MODEL_UNSUPPORTED")
    if body["target_schema"] == "gguf-v3" and any(
        dtype not in _GGUF_EXPORT_TYPES for _, _, dtype, _, _ in tensor_rows
    ):
        _q57_reject(body["source_root"], "GGUF target cannot represent one or more dtypes", "MODEL_UNSUPPORTED")
    if body["target_schema"] == "gguf-v3":
        for kind, value, dtype, shape, length in tensor_rows:
            tensor_id = value if kind == "merged" else value["semantic_tensor_id"]
            _, block_elements, block_bytes = _GGUF_TENSOR_TYPES[
                _GGUF_EXPORT_TYPES[dtype]
            ]
            elements = math.prod(shape)
            if (
                not shape
                or shape[-1] % block_elements
                or elements % block_elements
                or elements // block_elements * block_bytes != length
            ):
                _q57_reject(
                    body["source_root"],
                    f"GGUF target cannot encode tensor {tensor_id!r} exactly",
                    "MODEL_UNSUPPORTED",
                )
    plan = {**body, "plan_id": digest_bytes(canonical_bytes(body))}
    locations = _read_index(Path(cartridge), body["source_root"])
    layout = (
        _gguf_export_layout(Path(cartridge), root, plan)
        if body["target_schema"] == "gguf-v3"
        else _safetensors_export_layout(Path(cartridge), root, plan, locations)
    )
    sealed = {**plan, "artifact_size": layout["artifact_size"]}
    suffix = ".gguf" if body["target_schema"] == "gguf-v3" else ".safetensors"
    placeholder = {
        "path": "0" * 64 + suffix,
        "size": layout["artifact_size"],
        "digest": "sha256:" + "0" * 64,
    }
    provisional = {**sealed, "transition_bytes": 0}
    provisional_semantics = _artifact_semantics(
        root,
        provisional,
        _artifact_contract_template(Path(cartridge), root, provisional)
        if provisional["mode"] != "adapter"
        else [],
    )
    manifest_bytes = len(canonical_bytes(
        _export_manifest(
            Path(cartridge), root, provisional, placeholder, provisional_semantics
        )
    ))
    if manifest_bytes > _EXPORT_MANIFEST_BYTES:
        _q57_reject(
            body["source_root"],
            "portable export manifest exceeds its 100 MB interpretation bound",
            "MODEL_UNSUPPORTED",
        )
    return {
        **sealed,
        "transition_bytes": max(
            min(layout["artifact_size"], PAGE_BYTES), manifest_bytes
        ),
    }


def _export_plan(cartridge: Path, value: object) -> tuple[dict, dict, dict]:
    if not isinstance(value, dict) or set(value) != _SEALED_EXPORT_PLAN_FIELDS:
        _q57_reject("export:plan", "sealed export plan has an incorrect field set", "INVALID_REQUEST")
    expected = export_shape(cartridge, {name: value[name] for name in _EXPORT_PLAN_FIELDS})
    if value != expected:
        _q57_reject(value.get("plan_id", "export:plan"), "sealed export plan changed after admission", "IDENTITY_MISMATCH")
    root = load_root(cartridge, value["source_root"])
    locations = _read_index(cartridge, value["source_root"])
    layout = (
        _gguf_export_layout(cartridge, root, value)
        if value["target_schema"] == "gguf-v3"
        else _safetensors_export_layout(cartridge, root, value, locations)
    )
    return value, root, layout


def _export_chunks(
    cartridge: Path,
    root_digest: str,
    layout: dict,
    merged_tensors: Mapping[str, bytes] | None,
):
    expected_merged = {
        value for kind, value, _, _ in layout["rows"] if kind == "merged"
    }
    if (
        (not expected_merged and merged_tensors is not None)
        or (expected_merged and (
            not isinstance(merged_tensors, Mapping)
            or set(merged_tensors) != expected_merged
        ))
    ):
        _q57_reject(root_digest, "merged export tensor set differs from its sealed layout", "INVALID_REQUEST")
    for start in range(0, len(layout["prefix"]), PAGE_BYTES):
        yield layout["prefix"][start:start + PAGE_BYTES]
    cursor = 0
    locations = _read_index(cartridge, root_digest)
    for kind, value, offset, length in layout["rows"]:
        gap = offset - cursor
        while gap:
            part = min(gap, PAGE_BYTES)
            yield b"\0" * part
            gap -= part
        if kind == "tensor":
            chunks = _tensor_chunks(cartridge, root_digest, value)
        elif kind == "merged":
            payload = merged_tensors[value]
            if not isinstance(payload, bytes):
                _q57_reject(root_digest, "merged export tensor is not immutable bytes", "INVALID_REQUEST")
            chunks = (payload,)
        else:
            chunks = (_read_page(cartridge, locations[value]),)
        observed = 0
        for payload in chunks:
            observed += len(payload)
            for start in range(0, len(payload), PAGE_BYTES):
                yield payload[start:start + PAGE_BYTES]
        if observed != length:
            _q57_reject(root_digest, "exported row length changed during streaming", "PAGE_CORRUPT")
        cursor = offset + length


def _sha256_path(path: Path, object_id: str) -> tuple[int, str]:
    """Hash one artifact through bounded reads and return its exact byte count."""

    size = 0
    hasher = hashlib.sha256()
    try:
        with path.open("rb") as handle:
            while payload := handle.read(PAGE_BYTES):
                size += len(payload)
                hasher.update(payload)
    except (OSError, ValueError) as error:
        _q57_reject(object_id, f"artifact read failed: {error}", "SOURCE_UNAVAILABLE")
    return size, f"sha256:{hasher.hexdigest()}"


def _export_artifact_contracts(
    path: Path, artifact_digest: str, target_schema: str, object_id: str
) -> list[dict]:
    """Read back every exported tensor and bind its logical value independently of layout."""

    parser = _gguf_header if target_schema == "gguf-v3" else _safetensors_header
    source_hasher = artifact_hasher(artifact_digest, object_id)
    try:
        with path.open("rb") as handle:
            data_start, _, _, tensors = parser(handle, object_id, source_hasher)
            contracts = []
            for name, dtype, shape, start, end in sorted(tensors):
                handle.seek(data_start + start)
                remaining = end - start
                value_hasher = blake3()
                while remaining:
                    payload = _read_exact(
                        handle,
                        min(PAGE_BYTES, remaining),
                        object_id,
                        f"exported tensor {name}",
                    )
                    value_hasher.update(payload)
                    remaining -= len(payload)
                contracts.append({
                    "semantic_tensor_id": name,
                    "dtype": dtype,
                    "shape": list(shape),
                    "value_digest": f"blake3:{value_hasher.hexdigest()}",
                })
    except OSError as error:
        _q57_reject(object_id, f"export artifact readback failed: {error}", "SOURCE_UNAVAILABLE")
    return contracts


def _verify_export_artifact_contracts(
    cartridge: Path,
    root: dict,
    plan: dict,
    contracts: list[dict],
) -> None:
    expected = _artifact_contract_template(cartridge, root, plan)
    merged_ids = {
        value
        for kind, value, _, _, _ in _full_export_rows(cartridge, root, plan)
        if kind == "merged"
    }
    if len(contracts) != len(expected):
        _q57_reject(plan["source_root"], "export artifact changed the tensor catalog")
    for observed, declared in zip(contracts, expected, strict=True):
        if (
            {name: observed[name] for name in ("semantic_tensor_id", "dtype", "shape")}
            != {name: declared[name] for name in ("semantic_tensor_id", "dtype", "shape")}
            or (
                observed["semantic_tensor_id"] not in merged_ids
                and observed["value_digest"] != declared["value_digest"]
            )
        ):
            _q57_reject(plan["source_root"], "export artifact changed one declared tensor semantic")


def _stream_export_file(
    cartridge: Path,
    operation_id: str,
    root_digest: str,
    plan: dict,
    layout: dict,
    merged_tensors: Mapping[str, bytes] | None,
    capacity_controller: CapacityTransitionController,
) -> tuple[Path, int, str]:
    directory = cartridge / "exports" / "artifacts"
    if not isinstance(capacity_controller, CapacityCoordinator):
        _capacity_reject(
            operation_id, "export requires the concrete capacity coordinator", "INVALID_REQUEST"
        )
    if not directory.exists():
        _claimed_directories(
            capacity_controller,
            operation_id,
            f"export:{plan['plan_id']}:artifact-directory",
            directory,
            operation_id,
        )
    pending = directory / f".{operation_id}.pending"
    hasher = hashlib.sha256()
    size = 0

    def discard_pending() -> None:
        try:
            pending.unlink(missing_ok=True)
        except OSError as error:
            _q57_reject(
                operation_id,
                f"failed export cannot discard its pending extent: {error}",
                "DURABILITY_UNSUPPORTED",
            )

    try:
        _claimed_store_write(
            capacity_controller,
            operation_id,
            f"export:{plan['plan_id']}:artifact-start",
            write=lambda: pending.open("wb").close(),
        )
        for chunk_index, payload in enumerate(
            _export_chunks(cartridge, root_digest, layout, merged_tensors)
        ):
            if not payload:
                continue

            def append(payload=payload) -> None:
                with pending.open("ab", buffering=0) as handle:
                    if handle.write(payload) != len(payload):
                        raise OSError(errno.ENOSPC, "export chunk write was incomplete")
                    os.fsync(handle.fileno())
                    command = getattr(fcntl, "F_FULLFSYNC", None)
                    if command is not None:
                        fcntl.fcntl(handle.fileno(), command)

            _claimed_store_write(
                capacity_controller,
                operation_id,
                f"export:{plan['plan_id']}:artifact-chunk-{chunk_index}",
                payload_bytes=len(payload),
                write=append,
            )
            hasher.update(payload)
            size += len(payload)
    except CassetteError:
        discard_pending()
        raise
    except OSError as error:
        discard_pending()
        if error.errno == errno.ENOSPC:
            raise
        _q57_reject(operation_id, f"export stream failed: {error}", "DURABILITY_UNSUPPORTED")
    if size != plan["artifact_size"]:
        discard_pending()
        _q57_reject(operation_id, "export stream did not fill its admitted extent")
    digest = f"sha256:{hasher.hexdigest()}"
    readback = hashlib.sha256()
    try:
        with pending.open("rb") as handle:
            while payload := handle.read(PAGE_BYTES):
                readback.update(payload)
    except OSError as error:
        discard_pending()
        _q57_reject(operation_id, f"export readback failed: {error}", "DURABILITY_UNSUPPORTED")
    if f"sha256:{readback.hexdigest()}" != digest:
        discard_pending()
        _q57_reject(operation_id, "export readback digest changed", "SOURCE_REVISION_CHANGED")
    suffix = ".gguf" if plan["target_schema"] == "gguf-v3" else ".safetensors"
    destination = directory / f"{digest.partition(':')[2]}{suffix}"
    if destination.exists():
        existing_size, existing_digest = _sha256_path(destination, digest)
        if existing_size != size or existing_digest != digest:
            discard_pending()
            _q57_reject(digest, "existing export artifact bytes changed", "SOURCE_REVISION_CHANGED")
        discard_pending()
    else:
        def publish() -> None:
            try:
                os.replace(pending, destination)
            except OSError as error:
                if error.errno == errno.ENOSPC:
                    raise
                _q57_reject(
                    operation_id,
                    f"export artifact publication failed: {error}",
                    "DURABILITY_UNSUPPORTED",
                )
            _sync_directory(directory, operation_id)

        _claimed_store_write(
            capacity_controller,
            operation_id,
            f"export:{plan['plan_id']}:artifact-publication",
            write=publish,
        )
    return destination, size, digest


def _tuple_from_record(provenance: Mapping[str, object]) -> IdentityTuple:
    record = provenance["identity_material"]
    return IdentityTuple(
        revision_kind=provenance["revision_kind"],
        source_kind=record["source_kind"],
        source_alias=provenance["source_alias"],
        canonical_locator=record["locator"],
        requested_revision=provenance["requested_revision"],
        immutable_revision=record["immutable_revision"],
        artifacts=tuple(ArtifactIdentity(**artifact) for artifact in record["artifacts"]),
        format_versions=tuple(tuple(item) for item in record["format_versions"]),
        tensor_index_digest=record["tensor_index_digest"],
        config_digest=record["config_digest"],
        architecture=record["architecture"],
        operator_set=tuple(record["operator_set"]),
        tokenizer_digest=record["tokenizer_digest"],
        processor_digest=record["processor_digest"],
        template_digest=record["template_digest"],
        precision_scheme=record["precision_scheme"],
        license_digest=record["license_digest"],
        parent_ids=tuple(record["parent_ids"]),
        transform_manifest_digest=record["transform_manifest_digest"],
    )


def _export_manifest(
    cartridge: Path,
    root: dict,
    plan: dict,
    artifact_record: dict,
    artifact_semantics: dict | None,
) -> dict:
    """Build one self-contained derivative manifest from fixed-width artifact evidence."""

    source_material, source_record = _material_from_provenance(
        root["provenance"], plan["source_root"]
    )
    semantic_manifest = _export_semantic_manifest(
        cartridge, plan["source_root"], root
    )
    if digest_bytes(canonical_bytes(semantic_manifest)) != plan["semantic_binding"]:
        _q57_reject(plan["source_root"], "export semantic sidecar changed after admission")
    format_name, format_version = (
        ("gguf", "3") if plan["target_schema"] == "gguf-v3" else ("safetensors", "1")
    )
    exported_material = IdentityTuple(
        revision_kind="exported",
        source_kind="cassette",
        source_alias=f"export:{root['identity']}",
        canonical_locator=f"cassette-export:{plan['plan_id']}",
        requested_revision=plan["source_root"],
        immutable_revision=artifact_record["digest"],
        artifacts=(ArtifactIdentity(**artifact_record),),
        format_versions=((format_name, format_version),),
        tensor_index_digest=digest_bytes(canonical_bytes(
            artifact_semantics["tensor_contracts"]
            if artifact_semantics is not None
            else root["deltas"][-1]
        )),
        config_digest=source_record["config_digest"],
        architecture=source_record["architecture"],
        operator_set=tuple(root["operators"]),
        tokenizer_digest=root["semantic_assets"]["tokenizer"],
        processor_digest=root["semantic_assets"]["processor"],
        template_digest=root["semantic_assets"]["template"],
        precision_scheme=(
            artifact_semantics["precision"]
            if artifact_semantics is not None
            else source_record["precision_scheme"]
        ),
        license_digest=source_record["license_digest"],
        parent_ids=(root["identity"],),
        transform_manifest_digest=plan["plan_id"],
    )
    manifest_plan = {name: plan[name] for name in _MANIFEST_EXPORT_PLAN_FIELDS}
    export_id = digest_bytes(canonical_bytes({
        "revision": plan["source_root"],
        "target_schema": plan["target_schema"],
        "export_transform": plan["plan_id"],
        "artifact_digests": [artifact_record],
    }))
    return {
        "export_id": export_id,
        "plan": manifest_plan,
        "artifact": artifact_record,
        "artifact_role": "DERIVATIVE_NOT_PARAMETER_AUTHORITY",
        "parameter_authority": {
            "kind": "cartridge_root", "root_digest": plan["source_root"]
        },
        "semantic_manifest": semantic_manifest,
        "artifact_semantics": artifact_semantics,
        "exported_revision": {
            "revision_kind": exported_material.revision_kind,
            "source_alias": exported_material.source_alias,
            "requested_revision": exported_material.requested_revision,
            "identity_material": _identity_record(exported_material),
        },
        "source_revision": {
            "revision_kind": source_material.revision_kind,
            "source_alias": source_material.source_alias,
            "requested_revision": source_material.requested_revision,
            "identity_material": source_record,
        },
    }


def _export_revision(
    cartridge: str | Path,
    operation_id: str,
    plan: dict,
    capacity_controller: CapacityTransitionController,
    merged_tensors: Mapping[str, bytes] | None = None,
) -> dict:
    """Stream one derivative artifact on the cartridge while retaining one root authority."""

    cartridge = Path(cartridge)
    plan, root, layout = _export_plan(cartridge, plan)
    artifact, size, artifact_digest = _stream_export_file(
        cartridge,
        operation_id,
        plan["source_root"],
        plan,
        layout,
        merged_tensors,
        capacity_controller,
    )
    artifact_record = {"path": artifact.name, "size": size, "digest": artifact_digest}
    contracts = (
        _export_artifact_contracts(
            artifact, artifact_digest, plan["target_schema"], operation_id
        )
        if plan["mode"] != "adapter"
        else []
    )
    if plan["mode"] != "adapter":
        _verify_export_artifact_contracts(cartridge, root, plan, contracts)
    manifest = _export_manifest(
        cartridge,
        root,
        plan,
        artifact_record,
        _artifact_semantics(root, plan, contracts),
    )
    export_id = manifest["export_id"]
    manifest_payload = canonical_bytes(manifest)
    if max(min(size, PAGE_BYTES), len(manifest_payload)) != plan["transition_bytes"]:
        _q57_reject(operation_id, "export transition size changed after plan sealing")
    manifests = cartridge / "exports" / "manifests"
    path = manifests / _content_hex(export_id, export_id)
    if path.exists() and path.read_bytes() != manifest_payload:
        _q57_reject(export_id, "existing export manifest bytes do not match their identity")
    if not path.exists():
        _claimed_durable_replace(
            capacity_controller,
            operation_id,
            f"export:{export_id}:manifest",
            path,
            manifest_payload,
            f"export:{export_id}",
            "payload_bytes",
        )
    return {
        "export_id": export_id,
        "artifact_digest": artifact_digest,
        "artifact_size": size,
        "manifest_size": len(manifest_payload),
        "target_schema": plan["target_schema"],
        "manifest_path": str(path.relative_to(cartridge)),
        "artifact_path": str(artifact.relative_to(cartridge)),
    }


def export_revision(
    cartridge: str | Path,
    operation_id: str,
    plan: dict,
    capacity_controller: CapacityTransitionController,
    merged_tensors: Mapping[str, bytes] | None = None,
) -> dict:
    """Export one derivative through store-owned exact durable transitions."""

    if not isinstance(capacity_controller, CapacityCoordinator):
        _capacity_reject(operation_id, "export requires a next-transition controller", "INVALID_REQUEST")
    return _export_revision(cartridge, operation_id, plan, capacity_controller, merged_tensors)


def _load_export(cartridge: Path, export_id: str) -> dict:
    path = cartridge / "exports" / "manifests" / _content_hex(export_id, export_id)
    try:
        with path.open("rb") as handle:
            payload = handle.read(_EXPORT_MANIFEST_BYTES + 1)
        if len(payload) > _EXPORT_MANIFEST_BYTES:
            _q57_reject(export_id, "export manifest exceeds its 100 MB bound")
        manifest = json.loads(payload, object_pairs_hook=_unique_object)
    except (OSError, UnicodeDecodeError, json.JSONDecodeError, ValueError) as error:
        _q57_reject(export_id, f"export manifest is unavailable or malformed: {error}")
    if (
        canonical_bytes(manifest) != payload
        or not isinstance(manifest, dict)
        or set(manifest) != _EXPORT_MANIFEST_FIELDS
        or manifest.get("export_id") != export_id
    ):
        _q57_reject(export_id, "export manifest is not exact canonical content")
    plan = manifest["plan"]
    if (
        not isinstance(plan, dict)
        or set(plan) != _MANIFEST_EXPORT_PLAN_FIELDS
        or type(plan["artifact_size"]) is not int
        or not 0 < plan["artifact_size"] <= _MAX_UNSIGNED_BYTES
        or any(
            not isinstance(plan[field], str)
            for field in (
                "version", "source_root", "source_identity", "target_schema", "mode",
                "semantic_binding", "plan_id",
            )
        )
    ):
        _q57_reject(export_id, "export manifest carries a malformed sealed plan")
    plan_body = {name: plan[name] for name in _EXPORT_PLAN_FIELDS}
    if (
        plan["version"] != "q26-export-v1"
        or plan["target_schema"] not in _EXPORT_TARGETS
        or plan["mode"] not in {"adapter", "full", "merged"}
        or (plan["mode"] == "adapter")
        != (plan["target_schema"] == "adapter-safetensors-v1")
        or any(
            re.fullmatch(r"blake3:[0-9a-f]{64}", plan[field]) is None
            for field in ("source_root", "source_identity", "semantic_binding", "plan_id")
        )
        or (
            plan["delta_id"] is not None
            and (
                not isinstance(plan["delta_id"], str)
                or re.fullmatch(r"blake3:[0-9a-f]{64}", plan["delta_id"]) is None
            )
        )
        or (
            plan["adapter_rank"] is not None
            and (type(plan["adapter_rank"]) is not int or plan["adapter_rank"] <= 0)
        )
        or (
            plan["adapter_scale"] is not None
            and not isinstance(plan["adapter_scale"], str)
        )
        or (
            plan["mode"] == "full"
            and any(
                plan[field] is not None
                for field in ("delta_id", "adapter_rank", "adapter_scale")
            )
        )
        or (
            plan["mode"] in {"adapter", "merged"}
            and any(
                plan[field] is None
                for field in ("delta_id", "adapter_rank", "adapter_scale")
            )
        )
        or plan["plan_id"] != digest_bytes(canonical_bytes(plan_body))
    ):
        _q57_reject(export_id, "export manifest carries a foreign or altered plan")
    semantic = manifest["semantic_manifest"]
    if (
        not isinstance(semantic, dict)
        or set(semantic) != _EXPORT_SEMANTIC_FIELDS
        or semantic["version"] != "q10-export-semantics-v1"
        or not isinstance(semantic["graph"], dict)
        or set(semantic["graph"]) != {"architecture", "operators", "plans"}
        or not isinstance(semantic["semantic_assets"], dict)
        or not isinstance(semantic["tensor_contracts"], list)
        or not isinstance(semantic["ordered_deltas"], list)
    ):
        _q57_reject(export_id, "export semantic sidecar is malformed or detached")
    try:
        semantic_digest = digest_bytes(canonical_bytes(semantic))
    except (OverflowError, TypeError, ValueError) as error:
        _q57_reject(export_id, f"export semantic sidecar is not bounded canonical JSON: {error}")
    if semantic_digest != plan["semantic_binding"]:
        _q57_reject(export_id, "export semantic sidecar is malformed or detached")
    artifact_semantics = manifest["artifact_semantics"]
    if plan["mode"] == "adapter":
        if artifact_semantics is not None:
            _q57_reject(export_id, "adapter export cannot claim standalone tensor semantics")
    elif (
        not isinstance(artifact_semantics, dict)
        or set(artifact_semantics) != _EXPORT_ARTIFACT_SEMANTIC_FIELDS
        or artifact_semantics["version"] != "q10-export-artifact-semantics-v1"
        or artifact_semantics["source_identity"] != plan["source_identity"]
        or not isinstance(artifact_semantics["graph"], dict)
        or set(artifact_semantics["graph"]) != {"architecture", "operators", "plans"}
        or not isinstance(artifact_semantics["semantic_assets"], dict)
        or not isinstance(artifact_semantics["precision"], str)
        or not artifact_semantics["precision"]
        or not isinstance(artifact_semantics["tensor_contracts"], list)
        or artifact_semantics["ordered_deltas"] != []
    ):
        _q57_reject(export_id, "full artifact semantic sidecar is malformed or detached")
    if artifact_semantics is None:
        if not semantic["ordered_deltas"] or not isinstance(semantic["ordered_deltas"][-1], dict):
            _q57_reject(export_id, "adapter export lacks one ordered delta semantic")
        exported_tensor_material = semantic["ordered_deltas"][-1]
    else:
        exported_tensor_material = artifact_semantics["tensor_contracts"]
        expected_artifact_precision = (
            _MERGED_EXPORT_PRECISION
            if plan["mode"] == "merged"
            else semantic["precision"]
        )
        if (
            artifact_semantics["graph"] != {
                "architecture": semantic["graph"]["architecture"],
                "operators": semantic["graph"]["operators"],
                "plans": [],
            }
            or artifact_semantics["semantic_assets"] != semantic["semantic_assets"]
            or artifact_semantics["precision"] != expected_artifact_precision
            or (
                plan["mode"] == "full"
                and artifact_semantics["tensor_contracts"] != semantic["tensor_contracts"]
            )
        ):
            _q57_reject(export_id, "artifact semantics change a bound graph, asset, or precision")
    artifact = manifest["artifact"]
    expected_suffix = ".gguf" if plan["target_schema"] == "gguf-v3" else ".safetensors"
    if (
        not isinstance(artifact, dict)
        or set(artifact) != {"path", "size", "digest"}
        or not isinstance(artifact["path"], str)
        or Path(artifact["path"]).name != artifact["path"]
        or not artifact["path"].endswith(expected_suffix)
        or any(ord(character) < 32 or ord(character) == 127 for character in artifact["path"])
        or type(artifact["size"]) is not int
        or artifact["size"] != plan["artifact_size"]
        or not isinstance(artifact["digest"], str)
        or re.fullmatch(r"sha256:[0-9a-f]{64}", artifact["digest"]) is None
    ):
        _q57_reject(export_id, "export artifact record is malformed or detached")
    if (
        manifest["artifact_role"] != "DERIVATIVE_NOT_PARAMETER_AUTHORITY"
        or manifest["parameter_authority"]
        != {"kind": "cartridge_root", "root_digest": plan["source_root"]}
    ):
        _q57_reject(export_id, "export manifest declares a second parameter authority")
    try:
        source_material = _tuple_from_record(manifest["source_revision"])
        exported_material = _tuple_from_record(manifest["exported_revision"])
    except (KeyError, TypeError, ValueError, CassetteError) as error:
        _q57_reject(export_id, f"export revision evidence is malformed: {error}")
    source_record = _identity_record(source_material)
    exported_record = _identity_record(exported_material)
    expected_format = (
        [["gguf", "3"]]
        if plan["target_schema"] == "gguf-v3"
        else [["safetensors", "1"]]
    )
    if (
        model_identity(source_material) != plan["source_identity"]
        or semantic["source_identity"] != plan["source_identity"]
        or semantic["graph"].get("architecture") != source_record["architecture"]
        or semantic["graph"].get("operators") != source_record["operator_set"]
        or semantic["semantic_assets"] != {
            "processor": source_record["processor_digest"],
            "template": source_record["template_digest"],
            "tokenizer": source_record["tokenizer_digest"],
        }
        or semantic["precision"] != source_record["precision_scheme"]
        or exported_record["artifacts"] != [artifact]
        or exported_material.revision_kind != "exported"
        or exported_record["source_kind"] != "cassette"
        or exported_record["locator"] != f"cassette-export:{plan['plan_id']}"
        or exported_record["immutable_revision"] != artifact["digest"]
        or exported_record["format_versions"] != expected_format
        or exported_record["tensor_index_digest"]
        != digest_bytes(canonical_bytes(exported_tensor_material))
        or exported_record["precision_scheme"] != (
            artifact_semantics["precision"]
            if artifact_semantics is not None
            else source_record["precision_scheme"]
        )
        or exported_record["parent_ids"] != [plan["source_identity"]]
        or exported_record["transform_manifest_digest"] != plan["plan_id"]
    ):
        _q57_reject(export_id, "export semantic or identity evidence contradicts its plan")
    if source_material.revision_kind == "tuned" and (
        len(source_record["parent_ids"]) != 1
        or not semantic["ordered_deltas"]
        or not isinstance(semantic["ordered_deltas"][-1], dict)
        or semantic["ordered_deltas"][-1].get("base_identity")
        != source_record["parent_ids"][0]
        or source_record["transform_manifest_digest"]
        != digest_bytes(canonical_bytes(semantic["ordered_deltas"]))
    ):
        _q57_reject(export_id, "tuned export does not bind its parent and ordered deltas")
    if (
        (plan["mode"] == "full" and semantic["ordered_deltas"])
        or (
            plan["mode"] in {"adapter", "merged"}
            and (
                source_material.revision_kind != "tuned"
                or not semantic["ordered_deltas"]
                or not isinstance(semantic["ordered_deltas"][-1], dict)
                or semantic["ordered_deltas"][-1].get("delta_id") != plan["delta_id"]
            )
        )
    ):
        _q57_reject(export_id, "export mode cannot represent its ordered delta history")
    expected = digest_bytes(canonical_bytes({
        "revision": plan["source_root"],
        "target_schema": plan["target_schema"],
        "export_transform": plan["plan_id"],
        "artifact_digests": [artifact],
    }))
    if expected != export_id:
        _q57_reject(export_id, "export identity does not bind its revision, transform, and artifact")
    return manifest


def import_export(
    source_cartridge: str | Path,
    export_id: str,
    target_cartridge: str | Path,
    *,
    base_root: str | None = None,
) -> str:
    """Re-import one verified derivative and recover its represented semantic revision."""

    source_cartridge = Path(source_cartridge)
    manifest = _load_export(source_cartridge, export_id)
    artifact_record = manifest["artifact"]
    artifact = source_cartridge / "exports" / "artifacts" / artifact_record["path"]
    observed_size, observed_digest = _sha256_path(artifact, export_id)
    if observed_size != artifact_record["size"] or observed_digest != artifact_record["digest"]:
        _q57_reject(export_id, "export artifact differs from its manifest", "SOURCE_REVISION_CHANGED")
    plan = manifest["plan"]
    if plan["mode"] in {"full", "merged"}:
        revision = manifest["exported_revision"]
        material = _tuple_from_record(revision)
        source = {artifact.name: artifact}
        imported = (
            import_gguf(source, target_cartridge, material)
            if plan["target_schema"] == "gguf-v3"
            else import_safetensors(source, target_cartridge, material)
        )
        imported_root = load_root(target_cartridge, imported)
        containers = imported_root["provenance"]["containers"]
        if (
            len(containers) != 1
            or containers[0]["metadata"].get("cassette.export.v1")
            != _export_sidecar(plan)
        ):
            _q57_reject(export_id, "full artifact is detached from its export plan")
        semantic = manifest["artifact_semantics"]
        observed_semantics = _export_semantic_manifest(
            Path(target_cartridge), imported, imported_root
        )
        if (
            observed_semantics["graph"] != semantic["graph"]
            or observed_semantics["semantic_assets"] != semantic["semantic_assets"]
            or observed_semantics["precision"] != semantic["precision"]
            or observed_semantics["tensor_contracts"] != semantic["tensor_contracts"]
            or observed_semantics["ordered_deltas"] != semantic["ordered_deltas"]
        ):
            _q57_reject(export_id, "re-imported full model lost a bound Q10/Q17 semantic")
        return imported
    if base_root is None:
        _q57_reject(export_id, "adapter import requires its exact base root", "DELTA_BASE_MISMATCH")
    base = load_root(target_cartridge, base_root)
    source_revision = manifest["source_revision"]
    child_material = _tuple_from_record(source_revision)
    if len(child_material.parent_ids) != 1 or base["identity"] != child_material.parent_ids[0]:
        _q57_reject(export_id, "adapter base identity differs from its export", "DELTA_BASE_MISMATCH")
    delta = manifest["plan"]["delta_id"]
    matches = [
        row for row in manifest["semantic_manifest"]["ordered_deltas"]
        if isinstance(row, dict) and row.get("delta_id") == delta
    ]
    if len(matches) != 1:
        _q57_reject(export_id, "adapter export names an absent ordered delta")
    delta_record = matches[0]
    semantic = manifest["semantic_manifest"]
    base_semantics = export_semantic_manifest(target_cartridge, base_root)
    if (
        base["deltas"] + [delta_record] != semantic["ordered_deltas"]
        or any(
            base_semantics[field] != semantic[field]
            for field in ("graph", "semantic_assets", "precision", "tensor_contracts")
        )
    ):
        _q57_reject(export_id, "adapter base cannot reconstruct the exported child")
    inspected = inspect_safetensors(artifact, artifact_record["digest"])
    sidecar = inspected["metadata"].get("cassette.export.v1")
    if sidecar != _export_sidecar(plan):
        _q57_reject(export_id, "adapter artifact detached from its export plan")
    data_start = inspected["data_start"]
    ordered = []
    with artifact.open("rb") as handle:
        for ordinal, tensor in enumerate(inspected["tensors"]):
            if tensor["semantic_tensor_id"] != f"delta.{ordinal:08d}":
                _q57_reject(export_id, "adapter tensors do not preserve delta order")
            handle.seek(data_start + tensor["offset"])
            ordered.append(_read_exact(handle, tensor["length"], export_id, "adapter page"))
    if [digest_bytes(payload) for payload in ordered] != delta_record["ordered_page_digests"]:
        _q57_reject(export_id, "adapter pages differ from their ordered delta identities", "PAGE_CORRUPT")
    child = append_training_delta(
        target_cartridge,
        base_root,
        child_material,
        delta_record["kind"],
        tuple(ordered),
        delta_record["manifest_digest"],
    )
    if child != plan["source_root"]:
        _q57_reject(export_id, "adapter re-import did not reconstruct the exact child root")
    if export_semantic_manifest(
        target_cartridge, child
    ) != manifest["semantic_manifest"]:
        _q57_reject(export_id, "adapter re-import lost a bound Q10/Q17 semantic")
    return child


_REVISION_DELTA_FIELDS = frozenset({
    "version", "base_root", "base_identity", "target_revision", "target_artifact",
    "replacements", "tensor_index_digest", "semantic_assets", "operators",
    "update_manifest_digest", "target_revision_record", "target_identity", "target_root",
})


def _replace_tensor_pages(tensor_maps: list[dict], replacements: Mapping[str, str]) -> list[dict]:
    return [
        {
            **tensor,
            "spans": [
                {**span, "page_digest": replacements.get(span["page_digest"], span["page_digest"])}
                for span in tensor["spans"]
            ],
        }
        for tensor in tensor_maps
    ]


def _canonical_safetensors_identity(
    cartridge: Path,
    base_root: str,
    tensor_maps: list[dict],
    replacement_payloads: Mapping[str, bytes],
) -> tuple[int, str]:
    header = {}
    cursor = 0
    for tensor in sorted(tensor_maps, key=lambda row: row["semantic_tensor_id"]):
        length = sum(span["length"] for span in tensor["spans"])
        header[tensor["semantic_tensor_id"]] = {
            "dtype": tensor["dtype"],
            "shape": tensor["shape"],
            "data_offsets": [cursor, cursor + length],
        }
        cursor += length
    encoded = canonical_bytes(header)
    encoded += b" " * (-len(encoded) % 8)
    prefix = len(encoded).to_bytes(8, "little") + encoded
    hasher = hashlib.sha256(prefix)
    locations = _read_index(cartridge, base_root)
    total = len(prefix)
    for tensor in sorted(tensor_maps, key=lambda row: row["semantic_tensor_id"]):
        tensor_offset = 0
        for span in tensor["spans"]:
            if span["tensor_offset"] != tensor_offset:
                _q57_reject(base_root, "updated tensor spans are discontinuous")
            page = replacement_payloads.get(span["page_digest"])
            if page is None:
                location = locations.get(span["page_digest"])
                if location is None:
                    _q57_reject(base_root, "updated tensor names an unavailable page", "PAGE_CORRUPT")
                page = _read_page(cartridge, location)
            end = span["offset"] + span["length"]
            if end > len(page):
                _q57_reject(base_root, "updated tensor span exceeds its page", "PAGE_CORRUPT")
            payload = page[span["offset"]:end]
            hasher.update(payload)
            tensor_offset += len(payload)
            total += len(payload)
    return total, "sha256:" + hasher.hexdigest()


def _updated_root_record(
    material: IdentityTuple,
    tensor_maps: list[dict],
    locations: tuple[PageLocation, ...],
) -> dict:
    identity_record = _identity_record(material)
    root = {
        "identity": model_identity(material),
        "parents": identity_record["parent_ids"],
        "provenance": {
            "revision_kind": material.revision_kind,
            "source_alias": material.source_alias,
            "requested_revision": material.requested_revision,
            "identity_material": identity_record,
            "containers": [{
                "path": identity_record["artifacts"][0]["path"],
                "format": "safetensors",
                "metadata": {},
            }],
        },
        "semantic_assets": {
            "processor": identity_record["processor_digest"],
            "template": identity_record["template_digest"],
            "tokenizer": identity_record["tokenizer_digest"],
        },
        "tensor_maps": tensor_maps,
        "operators": identity_record["operator_set"],
        "plans": [],
        "deltas": [],
    }
    root["integrity_root"] = _root_integrity(
        root, tuple(sorted(locations, key=lambda item: item.page_digest))
    )
    return root


def create_revision_delta(
    cartridge: str | Path,
    base_root: str,
    target_revision: str,
    replacements: Mapping[str, bytes],
) -> dict:
    """Describe one exact same-shape page update without publishing or staging any byte."""

    cartridge = Path(cartridge)
    base = load_root(cartridge, base_root)
    _digest("target_revision", target_revision, base_root)
    if not isinstance(replacements, Mapping) or not replacements:
        _q57_reject(base_root, "revision delta requires one or more replacement pages", "INVALID_REQUEST")
    index = _read_index(cartridge, base_root)
    normalized: dict[str, bytes] = {}
    rows = []
    for old_digest, payload in sorted(replacements.items()):
        _content_hex(old_digest, base_root)
        if old_digest not in index:
            _q57_reject(base_root, f"replacement base page {old_digest} is absent", "DELTA_BASE_MISMATCH")
        if not isinstance(payload, bytes) or not payload or len(payload) != index[old_digest].length:
            _q57_reject(base_root, "replacement payload must preserve one exact page length", "INVALID_REQUEST")
        new_digest = digest_bytes(payload)
        if new_digest == old_digest:
            _q57_reject(base_root, "revision delta cannot claim an unchanged replacement", "INVALID_REQUEST")
        normalized[new_digest] = payload
        rows.append({
            "old_page_digest": old_digest,
            "new_page_digest": new_digest,
            "length": len(payload),
        })
    if len(normalized) != len(rows):
        _q57_reject(base_root, "revision delta replacement pages must remain one-to-one", "INVALID_REQUEST")
    mapping = {row["old_page_digest"]: row["new_page_digest"] for row in rows}
    tensor_maps = _replace_tensor_pages(base["tensor_maps"], mapping)
    size, artifact_digest = _canonical_safetensors_identity(
        cartridge, base_root, tensor_maps, normalized
    )
    artifact = {"path": "model.safetensors", "size": size, "digest": artifact_digest}
    transform = {
        "version": "q54-page-delta-v1",
        "base_root": base_root,
        "base_identity": base["identity"],
        "target_revision": target_revision,
        "target_artifact": artifact,
        "replacements": rows,
        "tensor_index_digest": digest_bytes(canonical_bytes(tensor_maps)),
        "semantic_assets": base["semantic_assets"],
        "operators": base["operators"],
    }
    transform_digest = digest_bytes(canonical_bytes(transform))
    base_material, base_record = _material_from_provenance(base["provenance"], base_root)
    material = replace(
        base_material,
        revision_kind="updated",
        requested_revision=target_revision,
        immutable_revision=target_revision,
        artifacts=(ArtifactIdentity(**artifact),),
        format_versions=(("safetensors", "1"),),
        tensor_index_digest=transform["tensor_index_digest"],
        parent_ids=(base["identity"],),
        transform_manifest_digest=transform_digest,
    )
    lengths = {
        page_digest: location.length for page_digest, location in index.items()
    }
    lengths.update({digest: len(payload) for digest, payload in normalized.items()})
    required = {
        span["page_digest"] for tensor in tensor_maps for span in tensor["spans"]
    }
    abstract_locations = tuple(
        PageLocation(page_digest, page_digest, 0, lengths[page_digest])
        for page_digest in sorted(required)
    )
    root = _updated_root_record(material, tensor_maps, abstract_locations)
    target_root = digest_bytes(canonical_bytes(root))
    target_revision_record = {
        "revision_kind": material.revision_kind,
        "source_alias": material.source_alias,
        "requested_revision": material.requested_revision,
        "identity_material": _identity_record(material),
    }
    body = {
        **transform,
        "update_manifest_digest": transform_digest,
        "target_revision_record": target_revision_record,
        "target_identity": model_identity(material),
        "target_root": target_root,
    }
    return {"delta_digest": digest_bytes(canonical_bytes(body)), **body}


def _revision_delta_candidate(
    cartridge: str | Path,
    base_root: str,
    delta: object,
    payloads: Mapping[str, bytes],
) -> dict:
    """Recompute one Q54 candidate and its exact pre-mutation storage demand."""

    cartridge = Path(cartridge)
    if not isinstance(delta, dict) or set(delta) != _REVISION_DELTA_FIELDS | {"delta_digest"}:
        _q57_reject(base_root, "revision delta has an incorrect field set", "INVALID_REQUEST")
    body = {name: delta[name] for name in delta if name != "delta_digest"}
    if delta["delta_digest"] != digest_bytes(canonical_bytes(body)):
        _q57_reject(base_root, "declared revision-delta digest does not match its content", "PAGE_CORRUPT")
    if base_root != delta["base_root"]:
        _q57_reject(base_root, "revision delta names another base root", "DELTA_BASE_MISMATCH")
    base = load_root(cartridge, base_root)
    if base["identity"] != delta["base_identity"]:
        _q57_reject(base_root, "revision delta names another base identity", "DELTA_BASE_MISMATCH")
    if not isinstance(payloads, Mapping):
        _q57_reject(base_root, "revision delta payloads must be a digest map", "INVALID_REQUEST")
    expected = {row["new_page_digest"] for row in delta["replacements"]}
    if set(payloads) != expected:
        _q57_reject(base_root, "revision delta payload set is incomplete", "SOURCE_UNAVAILABLE")
    old_to_payload = {}
    for row in delta["replacements"]:
        payload = payloads[row["new_page_digest"]]
        if (
            not isinstance(payload, bytes)
            or len(payload) != row["length"]
            or digest_bytes(payload) != row["new_page_digest"]
        ):
            _q57_reject(row["new_page_digest"], "revision delta payload is corrupt", "PAGE_CORRUPT")
        old_to_payload[row["old_page_digest"]] = payload
    rebuilt = create_revision_delta(
        cartridge, base_root, delta["target_revision"], old_to_payload
    )
    if rebuilt != delta:
        _q57_reject(base_root, "revision delta does not reconstruct its declared target", "IDENTITY_MISMATCH")
    index = _read_index(cartridge, base_root)
    additions = []
    for digest in sorted(expected):
        if digest in index:
            _read_page(cartridge, index[digest])
        else:
            additions.append((digest, payloads[digest]))
    mapping = {
        row["old_page_digest"]: row["new_page_digest"] for row in delta["replacements"]
    }
    tensor_maps = _replace_tensor_pages(base["tensor_maps"], mapping)
    required = {
        span["page_digest"] for tensor in tensor_maps for span in tensor["spans"]
    }
    material = _tuple_from_record(delta["target_revision_record"])
    planned = {}
    segment_payload = bytearray()
    segment_rows = []

    def finish_segment() -> None:
        if not segment_rows:
            return
        segment_id = digest_bytes(bytes(segment_payload))
        planned.update({
            digest: PageLocation(digest, segment_id, offset, length)
            for digest, offset, length in segment_rows
        })
        segment_payload.clear()
        segment_rows.clear()

    for digest, payload in additions:
        if segment_payload and len(segment_payload) + len(payload) > SEGMENT_BYTES:
            finish_segment()
        segment_rows.append((digest, len(segment_payload), len(payload)))
        segment_payload.extend(payload)
    finish_segment()
    abstract = {**index, **planned}
    candidate_root = _updated_root_record(
        material,
        tensor_maps,
        tuple(sorted((abstract[digest] for digest in required), key=lambda row: row.page_digest)),
    )
    if (
        digest_bytes(canonical_bytes(candidate_root)) != delta["target_root"]
        or candidate_root["identity"] != delta["target_identity"]
    ):
        _q57_reject(base_root, "revision delta produced another target", "IDENTITY_MISMATCH")
    stage_bytes = _capacity_sum((
        sum(len(payload) for _, payload in additions),
        len(required) * _INDEX_RECORD.size,
        len(canonical_bytes(candidate_root)),
    ), base_root)
    return {
        "additions": tuple(additions),
        "base_index": index,
        "material": material,
        "locations": tuple(sorted(
            (abstract[digest] for digest in required), key=lambda row: row.page_digest
        )),
        "root": candidate_root,
        "required": required,
        "stage_bytes": stage_bytes,
        "tensor_maps": tensor_maps,
    }


def _revision_delta_demand(
    cartridge: Path,
    operation_id: str,
    base_root: str,
    target_root: str,
    candidate: dict,
) -> dict:
    publication_bytes = _generation_publication_bytes(
        cartridge,
        operation_id,
        target_root,
        candidate["root"],
        candidate["locations"],
        base_root,
    )
    return {
        "candidate_bytes": candidate["stage_bytes"],
        "publication_bytes": publication_bytes,
    }


def revision_delta_shape(
    cartridge: str | Path,
    operation_id: str,
    base_root: str,
    delta: object,
    payloads: Mapping[str, bytes],
) -> dict:
    """Return two exact consecutive Q53 transitions without claiming either one."""

    cartridge = Path(cartridge)
    candidate = _revision_delta_candidate(cartridge, base_root, delta, payloads)
    return _revision_delta_demand(
        cartridge, operation_id, base_root, delta["target_root"], candidate
    )


def _apply_revision_delta(
    cartridge: str | Path,
    operation_id: str,
    base_root: str,
    delta: object,
    payloads: Mapping[str, bytes],
    capacity_controller: CapacityTransitionController,
) -> str:
    """Verify, admit, stage, and return one exact unpublished Q54 target revision."""

    cartridge = Path(cartridge)
    candidate = _revision_delta_candidate(cartridge, base_root, delta, payloads)
    new_locations = _write_segments(
        cartridge,
        candidate["additions"],
        capacity_controller=capacity_controller,
        operation_id=operation_id,
        boundary_id=f"revision-delta:{delta['target_root']}:segments",
    )
    available = {
        **candidate["base_index"],
        **{row.page_digest: row for row in new_locations},
    }
    root_digest = _write_cartridge_root(
        cartridge,
        candidate["material"],
        _identity_record(candidate["material"]),
        [{"path": delta["target_artifact"]["path"], "format": "safetensors", "metadata": {}}],
        candidate["tensor_maps"],
        tuple(sorted(
            (available[digest] for digest in candidate["required"]),
            key=lambda row: row.page_digest,
        )),
        durable=True,
        capacity_controller=capacity_controller,
        operation_id=operation_id,
        boundary_id=f"revision-delta:{delta['target_root']}",
    )
    if root_digest != delta["target_root"] or load_root(cartridge, root_digest)["identity"] != delta["target_identity"]:
        _q57_reject(base_root, "revision delta produced another target", "IDENTITY_MISMATCH")
    return root_digest


def apply_revision_delta(
    cartridge: str | Path,
    operation_id: str,
    base_root: str,
    delta: object,
    payloads: Mapping[str, bytes],
    capacity_controller: CapacityTransitionController,
) -> str:
    """Apply one revision delta through store-owned exact durable transitions."""

    if not isinstance(capacity_controller, CapacityCoordinator):
        _capacity_reject(operation_id, "revision delta requires a next-transition controller", "INVALID_REQUEST")
    return _apply_revision_delta(
        cartridge, operation_id, base_root, delta, payloads, capacity_controller
    )


def _root_catalog(cartridge: Path) -> dict[str, dict]:
    directory = cartridge / "roots"
    if not directory.exists():
        return {}
    catalog = {}
    for path in sorted(directory.iterdir()):
        if path.name.startswith("."):
            continue
        if not path.is_file() or len(path.name) != 64 or any(character not in _HEX for character in path.name):
            _q57_reject(f"root:{path.name}", "root directory contains an unknown object")
        root_digest = f"blake3:{path.name}"
        catalog[root_digest] = load_root(cartridge, root_digest)
    return catalog


def revision_reachability(cartridge: str | Path, target: str) -> dict:
    """Recompute the exact immutable-root reachability proof required before Q6 removal."""

    cartridge = Path(cartridge)
    _content_hex(target, "revision:remove")
    catalog = _root_catalog(cartridge)
    if target in catalog:
        target_root = target
    else:
        matches = sorted(digest for digest, root in catalog.items() if root["identity"] == target)
        if len(matches) != 1:
            detail = "revision identity is ambiguous" if matches else "revision is absent"
            _q57_reject(target, detail, "INVALID_REQUEST")
        target_root = matches[0]
    identities: dict[str, list[str]] = {}
    for root_digest, root in catalog.items():
        identities.setdefault(root["identity"], []).append(root_digest)
    generation_roots = sorted({pin.root_digest for pin in _valid_generations(cartridge, True)})
    reachable = set(generation_roots)
    frontier = list(generation_roots)
    while frontier:
        root_digest = frontier.pop()
        for parent_identity in catalog[root_digest]["parents"]:
            for parent_root in identities.get(parent_identity, ()):
                if parent_root not in reachable:
                    reachable.add(parent_root)
                    frontier.append(parent_root)
    target_index = _read_index(cartridge, target_root)
    other_segments = {
        location.segment_id
        for root_digest in catalog
        if root_digest != target_root
        for location in _read_index(cartridge, root_digest).values()
    }
    unique_segments = sorted({
        location.segment_id for location in target_index.values()
    } - other_segments)
    paths = [
        f"roots/{_content_hex(target_root, target_root)}",
        f"indexes/{_content_hex(target_root, target_root)}",
        *[f"segments/{_content_hex(segment, segment)}" for segment in unique_segments],
    ]
    target_repair_replica = _repair_manifest_replica_path(cartridge, target_root)
    target_repair_primary = _repair_manifest_path(cartridge, target_root)
    if target_repair_replica.exists() or target_repair_primary.exists():
        target_repair, *_ = _repair_record(cartridge, target_root)
        target_objects = {
            target_root,
            target_repair["index_digest"],
            *[stripe["parity_digest"] for stripe in target_repair["stripes"]],
        }
        shared_objects = set()
        for other_root in catalog:
            if other_root == target_root:
                continue
            replica = _repair_manifest_replica_path(cartridge, other_root)
            primary = _repair_manifest_path(cartridge, other_root)
            if not replica.exists() and not primary.exists():
                continue
            other_repair, *_ = _repair_record(cartridge, other_root)
            shared_objects.update({
                other_root,
                other_repair["index_digest"],
                *[stripe["parity_digest"] for stripe in other_repair["stripes"]],
            })
        paths.extend((
            str(target_repair_primary.relative_to(cartridge)),
            str(target_repair_replica.relative_to(cartridge)),
            *[
                str(_repair_object_path(cartridge, digest).relative_to(cartridge))
                for digest in sorted(target_objects - shared_objects)
            ],
        ))
    catalog_record = [
        {"root_digest": digest, "identity": root["identity"], "parents": root["parents"]}
        for digest, root in sorted(catalog.items())
    ]
    body = {
        "version": "q6-reachability-v1",
        "target_root": target_root,
        "target_identity": catalog[target_root]["identity"],
        "current_root": None if not generation_roots else max(
            _valid_generations(cartridge, True), key=lambda pin: pin.generation
        ).root_digest,
        "generation_roots": generation_roots,
        "reachable_roots": sorted(reachable),
        "catalog_digest": digest_bytes(canonical_bytes(catalog_record)),
        "removable_paths": paths,
    }
    return {**body, "reachability_digest": digest_bytes(canonical_bytes(body))}


def _finish_revision_removal(cartridge: Path, tombstone: Path, record: dict) -> dict:
    root_path = f"roots/{_content_hex(record['target_root'], record['target_root'])}"
    paths = record["removable_paths"]
    if not isinstance(paths, list) or not paths or paths[0] != root_path or len(paths) != len(set(paths)):
        _q57_reject(record["target_root"], "revision-removal tombstone is malformed")
    removed = []
    for relative in paths:
        path = Path(relative)
        if path.is_absolute() or ".." in path.parts:
            _q57_reject(record["target_root"], "revision-removal path escapes the cartridge")
        destination = cartridge / path
        try:
            if destination.exists():
                destination.unlink()
                _sync_directory(destination.parent, f"remove:{record['target_root']}")
            removed.append(relative)
        except OSError as error:
            _q57_reject(record["target_root"], f"revision removal failed: {error}", "DURABILITY_UNSUPPORTED")
    try:
        tombstone.unlink(missing_ok=True)
        _sync_directory(tombstone.parent, f"remove:{record['target_root']}")
    except OSError as error:
        _q57_reject(record["target_root"], f"removal tombstone cleanup failed: {error}", "DURABILITY_UNSUPPORTED")
    return {"removed_root": record["target_root"], "removed_paths": removed}


def _revision_removal_record(cartridge: Path, target: str, reachability: object) -> dict:
    """Recompute one admissible removal record without changing cartridge bytes."""

    observed = revision_reachability(cartridge, target)
    if reachability != observed:
        _q57_reject(target, "reachability proof is stale, foreign, or malformed", "INVALID_REQUEST")
    target_root = observed["target_root"]
    if target_root == observed["current_root"]:
        _q57_reject(target_root, "current revision cannot be removed", "INVALID_REQUEST")
    if target_root in observed["reachable_roots"]:
        _q57_reject(target_root, "reachable revision cannot be removed", "INVALID_REQUEST")
    return {
        "target_root": target_root,
        "target_identity": observed["target_identity"],
        "reachability": observed,
        "removable_paths": observed["removable_paths"],
    }


def revision_removal_shape(
    cartridge: str | Path, target: str, reachability: object
) -> dict:
    """Return the exact Q53 tombstone demand after all removal refusals pass."""

    cartridge = Path(cartridge)
    _content_hex(target, "revision:remove")
    tombstone = cartridge / "removals" / f"{_content_hex(target, target)}.json"
    if tombstone.exists():
        record = _read_envelope(tombstone, f"remove:{target}", "ROOT_INVALID")
        if record.get("reachability") != reachability:
            _q57_reject(
                target,
                "removal retry carries another reachability proof",
                "IDEMPOTENCY_CONFLICT",
            )
    else:
        record = _revision_removal_record(cartridge, target, reachability)
    _, payload = _envelope(record)
    return {"journal_bytes": len(payload)}


def _remove_revision(
    cartridge: str | Path,
    operation_id: str,
    target: str,
    reachability: object,
    capacity_controller: CapacityTransitionController,
) -> dict:
    """Admit and remove one exact unreachable revision through a resumable tombstone."""

    cartridge = Path(cartridge)
    _content_hex(target, "revision:remove")
    tombstone = cartridge / "removals" / f"{_content_hex(target, target)}.json"
    if tombstone.exists():
        record = _read_envelope(tombstone, f"remove:{target}", "ROOT_INVALID")
        if record.get("reachability") != reachability:
            _q57_reject(
                target,
                "removal retry carries another reachability proof",
                "IDEMPOTENCY_CONFLICT",
            )
    else:
        record = _revision_removal_record(cartridge, target, reachability)
    _, payload = _envelope(record)
    if tombstone.exists():
        return _finish_revision_removal(cartridge, tombstone, record)
    digest = digest_bytes(payload)
    if not digest:
        _q57_reject(record["target_root"], "revision-removal tombstone lacks an identity")
    _claimed_durable_replace(
        capacity_controller,
        operation_id,
        f"removal:{record['target_root']}:tombstone",
        tombstone,
        payload,
        f"remove:{record['target_root']}",
        "journal_bytes",
    )
    return _finish_revision_removal(cartridge, tombstone, record)


def remove_revision(
    cartridge: str | Path,
    operation_id: str,
    target: str,
    reachability: object,
    capacity_controller: CapacityTransitionController,
) -> dict:
    """Remove one revision through its store-owned tombstone transition."""

    if not isinstance(capacity_controller, CapacityCoordinator):
        _capacity_reject(operation_id, "revision removal requires a next-transition controller", "INVALID_REQUEST")
    return _remove_revision(
        cartridge, operation_id, target, reachability, capacity_controller
    )


def _transaction_reject(object_id: str, detail: str, code: str = "ROOT_INVALID") -> None:
    raise CassetteError(
        code=code,
        object_id=object_id,
        failed_invariant="Q25/Q60/Q73: durable generation transaction",
        retryability="retryable" if code == "SOURCE_UNAVAILABLE" else "terminal",
        detail=detail,
    )


def _transaction_id(value: object) -> str:
    if not isinstance(value, str) or _TRANSACTION_ID.fullmatch(value) is None:
        _transaction_reject(
            "transaction:unidentified",
            "transaction_id must contain 1-128 letters, digits, periods, underscores, or hyphens",
            "INVALID_REQUEST",
        )
    return value


def _transaction_digest(value: object, object_id: str) -> str:
    if (not isinstance(value, str) or not value.startswith("blake3:") or len(value) != 71
            or not set(value[7:]) <= _HEX):
        _transaction_reject(object_id, "a lowercase BLAKE3 digest is required")
    return value


def _envelope(record: dict) -> tuple[str, bytes]:
    record_digest = digest_bytes(canonical_bytes(record))
    return record_digest, canonical_bytes({"digest": record_digest, "record": record})


def _read_envelope(path: Path, object_id: str, error_code: str) -> dict:
    try:
        payload = path.read_bytes()
        value = json.loads(payload, object_pairs_hook=_unique_object)
        if canonical_bytes(value) != payload:
            raise ValueError("record is not canonical RFC 8785 JSON")
        if not isinstance(value, dict) or set(value) != {"digest", "record"}:
            raise ValueError("envelope must contain exactly digest and record")
        record = value["record"]
        if not isinstance(record, dict):
            raise ValueError("record must be an object")
        if value["digest"] != digest_bytes(canonical_bytes(record)):
            raise ValueError("record digest does not match its canonical bytes")
    except (OSError, UnicodeDecodeError, json.JSONDecodeError, ValueError, CassetteError) as error:
        _transaction_reject(object_id, f"durable record is unavailable or invalid: {error}", error_code)
    return record


def _fullsync_file(path: Path, object_id: str) -> None:
    try:
        with path.open("rb") as handle:
            _fullsync_descriptor(handle.fileno(), object_id, path.name)
    except OSError as error:
        if error.errno == errno.ENOSPC:
            raise
        _transaction_reject(object_id, f"F_FULLFSYNC failed for {path.name!r}: {error}", "DURABILITY_UNSUPPORTED")


def _fullsync_descriptor(descriptor: int, object_id: str, name: str) -> None:
    command = getattr(fcntl, "F_FULLFSYNC", None)
    if command is None:
        _transaction_reject(object_id, "macOS F_FULLFSYNC is unavailable", "DURABILITY_UNSUPPORTED")
    try:
        os.fsync(descriptor)
        fcntl.fcntl(descriptor, command)
    except OSError as error:
        if error.errno == errno.ENOSPC:
            raise
        _transaction_reject(object_id, f"F_FULLFSYNC failed for {name!r}: {error}", "DURABILITY_UNSUPPORTED")


def _sync_directory(path: Path, object_id: str) -> None:
    try:
        descriptor = os.open(path, os.O_RDONLY)
        try:
            os.fsync(descriptor)
        finally:
            os.close(descriptor)
    except OSError as error:
        if error.errno == errno.ENOSPC:
            raise
        _transaction_reject(object_id, f"directory sync failed for {path.name!r}: {error}", "DURABILITY_UNSUPPORTED")


def _missing_directories(path: Path) -> tuple[Path, ...]:
    """Return each absent directory from its existing parent to the requested path."""

    missing = []
    cursor = path
    while not cursor.exists():
        if cursor == cursor.parent:
            _transaction_reject(str(path), "durable record has no existing filesystem parent")
        missing.append(cursor)
        cursor = cursor.parent
    return tuple(reversed(missing))


def _claimed_durable_replace(
    capacity_controller: CapacityCoordinator,
    operation_id: str,
    boundary_id: str,
    path: Path,
    payload: bytes,
    object_id: str,
    byte_field: str,
) -> None:
    """Create parents, write, verify, and publish one record with every mutation observed."""

    if byte_field not in _TRANSITION_BYTE_FIELDS:
        _capacity_reject(operation_id, f"unknown durable byte field {byte_field!r}", "INVALID_REQUEST")
    missing = _missing_directories(path.parent)
    temporary = path.with_name(f".{path.name}.pending")
    temporary.unlink(missing_ok=True)
    write_bytes = (*((0,) * len(missing)), len(payload), 0)
    transition = CapacityTransition(
        operation_id,
        boundary_id,
        **{byte_field: len(payload)},
        declared_writes=len(write_bytes),
        write_bytes=write_bytes,
    )

    def commit(claim: CapacityClaim) -> None:
        try:
            for directory in missing:
                execute_claimed_write(claim, directory.mkdir)
                _sync_directory(directory.parent, object_id)

            def write_temporary() -> None:
                if temporary.write_bytes(payload) != len(payload):
                    raise OSError(errno.ENOSPC, "durable record write was incomplete")

            execute_claimed_write(claim, write_temporary)
            if temporary.read_bytes() != payload:
                _transaction_reject(object_id, f"readback changed {temporary.name!r}")
            _fullsync_file(temporary, object_id)
            execute_claimed_write(claim, lambda: os.replace(temporary, path))
            _sync_directory(path.parent, object_id)
        except CassetteError:
            temporary.unlink(missing_ok=True)
            raise
        except OSError as error:
            temporary.unlink(missing_ok=True)
            if error.errno == errno.ENOSPC:
                raise
            _transaction_reject(
                object_id,
                f"atomic record replacement failed: {error}",
                "DURABILITY_UNSUPPORTED",
            )

    _run_claimed_writes(capacity_controller, transition, commit)


def _transactions_path(cartridge: Path) -> Path:
    return cartridge / "transactions"


def campaign_head(cartridge: str | Path, key: str) -> dict | None:
    """Q44/Q60/Q80: read a verified campaign head and its immutable predecessor chain."""
    if not isinstance(key, str) or re.fullmatch(r"[A-Za-z0-9_-]{1,160}", key) is None:
        _transaction_reject(str(key), "campaign key must be a bounded path-free identifier", "INVALID_REQUEST")
    directory = Path(cartridge) / "campaign"
    for path in (Path(cartridge), directory, directory / "objects", directory / "heads"):
        if path.is_symlink() or (path.exists() and not path.is_dir()):
            _transaction_reject(key, "campaign directory is not an ordinary directory")
    head = directory / "heads" / key
    if not head.exists() and not head.is_symlink():
        return None

    def read(path: Path) -> bytes:
        try:
            descriptor = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
            with os.fdopen(descriptor, "rb") as handle:
                metadata = os.fstat(handle.fileno())
                if not stat.S_ISREG(metadata.st_mode) or metadata.st_nlink != 1:
                    _transaction_reject(key, "campaign object is linked or nonregular")
                return handle.read()
        except OSError as error:
            _transaction_reject(key, f"campaign object is unavailable: {error}")

    try:
        digest = read(head).decode("ascii")
        first, seen = None, set()
        while digest is not None:
            _digest("campaign digest", digest, key)
            if digest in seen:
                _transaction_reject(key, "campaign predecessor chain contains a cycle")
            seen.add(digest)
            payload = read(directory / "objects" / digest.split(":", 1)[1])
            record = json.loads(payload)
            if digest_bytes(payload) != digest or canonical_bytes(record) != payload or record["key"] != key:
                _transaction_reject(key, "campaign record identity or content changed")
            if first is None:
                first = {"digest": digest, **record}
            digest = record["previous"]
        return first
    except (ValueError, KeyError, UnicodeError) as error:
        _transaction_reject(key, f"campaign head is malformed: {error}")


def compare_campaign_head(
    capacity_controller: CapacityCoordinator, key: str, expected: str | None, value: dict,
) -> dict:
    """Q44/Q53/Q80: publish one immutable record under a process-exclusive head CAS."""
    cartridge = Path(capacity_controller.cartridge)
    descriptor = os.open(cartridge, os.O_RDONLY | os.O_NOFOLLOW)
    try:
        fcntl.flock(descriptor, fcntl.LOCK_EX)
        current = campaign_head(cartridge, key)
        if (current["digest"] if current else None) != expected:
            _transaction_reject(key, "campaign head differs from the expected predecessor", "IDEMPOTENCY_CONFLICT")
        record = {"key": key, "previous": expected, "value": value}
        payload = canonical_bytes(record)
        digest = digest_bytes(payload)
        directory = cartridge / "campaign"
        object_path = directory / "objects" / digest.split(":", 1)[1]
        if object_path.exists() or object_path.is_symlink():
            if object_path.is_symlink() or object_path.stat().st_nlink != 1 or object_path.read_bytes() != payload:
                _transaction_reject(key, "existing immutable campaign object differs")
        else:
            _claimed_durable_replace(capacity_controller, key, "campaign-object", object_path,
                                     payload, digest, "journal_bytes")
        _claimed_durable_replace(capacity_controller, key, "campaign-head", directory / "heads" / key,
                                 digest.encode("ascii"), key, "pointer_bytes")
        _fullsync_file(directory / "heads" / key, key)
        return campaign_head(cartridge, key)
    finally:
        fcntl.flock(descriptor, fcntl.LOCK_UN)
        os.close(descriptor)


def write_campaign_artifact(owner: CapacityCoordinator, attempt: str, name: str, payload: bytes) -> Path:
    """Q44/Q53: grant and publish one immutable off-drive campaign capture extent."""
    for value in (attempt, name):
        if not isinstance(value, str) or re.fullmatch(r"[A-Za-z0-9_.-]{1,160}", value) is None or value in {'.', '..'}:
            _transaction_reject(str(value), "capture name is not a bounded literal filename", "INVALID_REQUEST")
    path = owner.cartridge / "captures" / attempt / name
    if path.exists() or path.is_symlink():
        _transaction_reject(attempt, "immutable capture file already exists", "IDEMPOTENCY_CONFLICT")
    _claimed_durable_replace(owner, attempt, "capture-artifact", path, payload, name, "payload_bytes")
    return path


def verify_campaign_artifact(
    cartridge: str | Path,
    attempt: str,
    name: str,
    expected_digest: str,
    expected_bytes: int,
    *,
    maximum_bytes: int = 4096,
    include_rows: bool = False,
) -> dict:
    """Q44: read one bounded campaign probe through unlinked descriptors and verify its Cassette digest."""

    for value in (attempt, name):
        if (
            not isinstance(value, str)
            or re.fullmatch(r"[A-Za-z0-9_.-]{1,160}", value) is None
            or value in {".", ".."}
        ):
            _transaction_reject(str(value), "capture name is not a bounded literal filename", "INVALID_REQUEST")
    expected_digest = _transaction_digest(expected_digest, attempt)
    if (type(include_rows) is not bool or type(maximum_bytes) is not int or not 0 <= maximum_bytes <= 2097152
            or type(expected_bytes) is not int or not 0 <= expected_bytes <= maximum_bytes):
        _transaction_reject(attempt, "capture byte count exceeds its declared verification bound", "INVALID_REQUEST")
    descriptors = []
    try:
        descriptor = os.open(cartridge, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW | os.O_NONBLOCK)
        descriptors.append(descriptor)
        for component in ("captures", attempt):
            descriptor = os.open(
                component,
                os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW | os.O_NONBLOCK,
                dir_fd=descriptors[-1],
            )
            descriptors.append(descriptor)
            if not stat.S_ISDIR(os.fstat(descriptor).st_mode):
                _transaction_reject(attempt, "campaign artifact path component is not a directory")
        descriptor = os.open(name, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK, dir_fd=descriptors[-1])
        descriptors.append(descriptor)
        metadata = os.fstat(descriptor)
        if not stat.S_ISREG(metadata.st_mode) or metadata.st_nlink != 1:
            _transaction_reject(attempt, "campaign artifact is linked or nonregular")
        if metadata.st_size != expected_bytes:
            _transaction_reject(attempt, "campaign artifact byte count differs from the integrity probe")
        payload = bytearray()
        while len(payload) < expected_bytes:
            chunk = os.read(descriptor, expected_bytes - len(payload))
            if not chunk:
                _transaction_reject(attempt, "campaign artifact ended before its exact probe bound")
            payload.extend(chunk)
        observed_digest = digest_bytes(payload)
        if observed_digest != expected_digest:
            _transaction_reject(attempt, "campaign artifact digest differs from the integrity probe")
        proof = {
            "attempt": attempt,
            "name": name,
            "digest": observed_digest,
            "bytes": expected_bytes,
        }
        if include_rows:
            try:
                rows = [json.loads(line) for line in payload.splitlines()]
                if (not payload.endswith(b'\n') or not rows
                        or any(not isinstance(row, dict) or canonical_bytes(row) != line
                               for row, line in zip(rows, payload.splitlines(), strict=True))):
                    raise ValueError('trace rows are not complete canonical objects')
            except (ValueError, UnicodeError, TypeError) as error:
                _transaction_reject(attempt, f'campaign trace cannot be decoded: {error}')
            proof['rows'] = rows
        return proof
    except OSError as error:
        _transaction_reject(attempt, f"campaign artifact is absent or unavailable: {error}")
    finally:
        for descriptor in reversed(descriptors):
            os.close(descriptor)


def campaign_profile_io(owner: CapacityCoordinator, operation_id: str, pattern: dict) -> dict:
    """Q42/Q44/Q53: measure one claimed, unlinked temporary extent; closing or process exit frees it."""
    import time
    if set(pattern) not in ({"write_bytes", "read_bytes", "payload_digest"},
                            {"write_bytes", "read_bytes", "payload_digest", "offset_bytes"}):
        _transaction_reject(operation_id, "profile pattern requires exact write/read bytes and payload digest")
    write_bytes, read_bytes = pattern["write_bytes"], pattern["read_bytes"]
    offset = pattern.get('offset_bytes', 0)
    if type(offset) is not int or not 0 <= offset < SAFETENSORS_HEADER_BYTES + 8:
        _transaction_reject(operation_id, 'profile offset exceeds the bounded file-offset range', 'INVALID_REQUEST')
    if type(write_bytes) is not int or type(read_bytes) is not int or not 0 < read_bytes <= write_bytes <= 16 * 1024 * 1024:
        _transaction_reject(operation_id, "profile atom exceeds its bounded positive extent", "INVALID_REQUEST")
    payload = bytes(write_bytes)
    if digest_bytes(payload) != pattern["payload_digest"]:
        _transaction_reject(operation_id, "profile payload digest differs from its planned atom")
    def measure(claim):
        started = time.monotonic_ns()
        with execute_claimed_write(claim, lambda: tempfile.TemporaryFile(dir=owner.cartridge)) as handle:
            handle.seek(offset)
            count = execute_claimed_write(claim, lambda: handle.write(payload))
            if count != write_bytes:
                raise OSError(errno.ENOSPC, "profile scratch write was incomplete")
            handle.flush()
            handle.seek(offset)
            if digest_bytes(handle.read(write_bytes)) != pattern["payload_digest"]:
                _transaction_reject(operation_id, "profile full-extent readback digest differs")
            written = time.monotonic_ns()
            _fullsync_descriptor(handle.fileno(), operation_id, "temporary profile extent")
            flushed = time.monotonic_ns()
            handle.seek(offset)
            observed = handle.read(read_bytes)
            read_done = time.monotonic_ns()
            finished = read_done
            if observed != payload[:read_bytes]:
                _transaction_reject(operation_id, "profile readback differs from written bytes")
        return {"duration_seconds": (finished-started)/1e9, "write_seconds": (written-started)/1e9,
                "read_seconds": (read_done-flushed)/1e9, "flush_seconds": (flushed-written)/1e9,
                "readback_ok": True, "flush_ok": True, "errors": 0, "host_write_bytes": write_bytes,
                "physical_write_bytes": None, "path": str(owner.cartridge), "scratch_retention": "TEMPORARY_UNLINKED"}
    return _run_claimed_writes(owner, CapacityTransition(operation_id, "profile-atom", payload_bytes=write_bytes,
                               declared_writes=2, write_bytes=(0, write_bytes)), measure)


def _profile_extent_manifest(value, key):
    """Q6/Q60: reject malformed immutable lifecycle records before using their fields."""
    if not isinstance(value, dict):
        _transaction_reject(key, "profile extent manifest must be an object")
    status = value.get('status')
    if not isinstance(status, str):
        _transaction_reject(key, "profile extent lifecycle status must be text")
    fields = {'status', 'binding', 'lengths', 'operation_id', 'retention'}
    if status in {'RETAINED', 'SEALED', 'RECLAIMING', 'RECLAIMED'}:
        fields.add('identities')
    if status in {'SEALED', 'RECLAIMING', 'RECLAIMED'}:
        fields.update({'evidence_key', 'evidence_digest'})
    if status in {'RECLAIMING', 'RECLAIMED'}:
        fields.add('seal_digest')
    lengths = value.get('lengths')
    if (status not in {'PREPARED', 'RETAINED', 'SEALED', 'RECLAIMING', 'RECLAIMED'} or set(value) != fields
            or not isinstance(value.get('binding'), dict) or not isinstance(lengths, dict) or not lengths
            or any(role not in {'data', 'state'} or type(length) is not int or not 0 <= length < 2**63
                   for role, length in lengths.items()) or value.get('retention') != 'TEMPORARY'
            or not isinstance(value.get('operation_id'), str)
            or re.fullmatch(r'profile-[0-9a-f]{8}(?:-[0-9a-f]{4}){3}-[0-9a-f]{12}', value['operation_id']) is None):
        _transaction_reject(key, "profile extent manifest fields, identity or retention are invalid")
    if 'identities' in fields:
        identities = value['identities']
        if (not isinstance(identities, dict) or set(identities) != set(lengths)
                or any(not isinstance(identity, dict) or set(identity) != {'inode', 'bytes'}
                       or type(identity['inode']) is not int or identity['inode'] <= 0
                       or type(identity['bytes']) is not int or identity['bytes'] != lengths[role]
                       for role, identity in identities.items())):
            _transaction_reject(key, "profile extent identities differ from their declared lengths")
    for field in fields & {'evidence_digest', 'seal_digest'}:
        _digest(field, value[field], key)
    if 'evidence_key' in fields and (not isinstance(value['evidence_key'], str)
            or re.fullmatch(r'[A-Za-z0-9_-]{1,160}', value['evidence_key']) is None):
        _transaction_reject(key, "profile evidence key is invalid")
    return value


def grant_profile_extents(owner: CapacityCoordinator, key: str, binding: dict, lengths: dict):
    """Q42/Q53/Q60: retain a declared synthetic working set and reopen its exact files."""
    if (not isinstance(binding, dict) or not isinstance(lengths, dict) or not lengths
            or any(role not in {"data", "state"} or type(length) is not int or not 0 <= length < 2**63
                   for role, length in lengths.items())):
        _transaction_reject(key, "profile extents require an exact binding and data/state lengths", "INVALID_REQUEST")
    head = campaign_head(owner.cartridge, key)
    if head is None:
        operation = "profile-" + str(uuid.uuid4())
        directory = owner.cartridge / "transfers" / operation
        if directory.exists() or directory.is_symlink():
            _transaction_reject(key, "new profile namespace already exists", "IDEMPOTENCY_CONFLICT")
        head = compare_campaign_head(owner, key, None, {
            "status": "PREPARED", "binding": binding, "lengths": lengths,
            "operation_id": operation, "retention": "TEMPORARY"})
    value = _profile_extent_manifest(head['value'], key)
    if value['binding'] != binding or value['lengths'] != lengths:
        _transaction_reject(key, "saved profile extent binding or lengths differ")
    if value['status'] in {'SEALED', 'RECLAIMING', 'RECLAIMED'}:
        evidence = campaign_head(owner.cartridge, value['evidence_key'])
        if (evidence is None or evidence['digest'] != value['evidence_digest']
                or not isinstance(evidence['value'], dict) or evidence['value'].get('disposition') != 'ABANDONED'):
            _transaction_reject(key, "completed profile extents cannot start another measurement generation")
        if value['status'] != 'RECLAIMED':
            head = reclaim_profile_extents(owner, key, head['digest'] if value['status'] == 'SEALED' else value['seal_digest'])
        head = compare_campaign_head(owner, key, head['digest'], {
            'status': 'PREPARED', 'binding': binding, 'lengths': lengths,
            'operation_id': 'profile-' + str(uuid.uuid4()), 'retention': 'TEMPORARY'})
        value = _profile_extent_manifest(head['value'], key)
    if (value.get("binding") != binding or value.get("lengths") != lengths
            or value.get("retention") != "TEMPORARY" or value.get("status") not in {"PREPARED", "RETAINED"}
            or not isinstance(value.get("operation_id"), str)
            or re.fullmatch(r"profile-[0-9a-f-]{36}", value["operation_id"]) is None):
        _transaction_reject(key, "saved profile extent binding, retention or lifecycle differs")
    prepared_directory = owner.cartridge / 'transfers' / value['operation_id']
    if value['status'] == 'PREPARED' and (prepared_directory.exists() or prepared_directory.is_symlink()):
        # A crash before RETAINED leaves no inode proof. Preserve that namespace and start a fresh one.
        value = {**value, 'operation_id': 'profile-' + str(uuid.uuid4())}
        head = compare_campaign_head(owner, key, head['digest'], value)
    extents = {}
    try:
        for role, length in sorted(lengths.items()):
            extents[role] = grant_transfer_extent(owner.cartridge, value["operation_id"], role, length,
                capacity_controller=owner, require_existing=value["status"] == "RETAINED")
            try:
                fcntl.flock(extents[role].fd, fcntl.LOCK_SH | fcntl.LOCK_NB)
            except BlockingIOError:
                _capacity_reject(key, "profile extent reclamation currently owns the file", "CAPACITY_EXCEEDED", "retryable")
        identities = {role: {"inode": os.fstat(extent.fd).st_ino, "bytes": extent.length}
                      for role, extent in extents.items()}
        if value["status"] == "PREPARED":
            head = compare_campaign_head(owner, key, head["digest"],
                {**value, "status": "RETAINED", "identities": identities})
        elif value.get("identities") != identities:
            _transaction_reject(key, "retained profile file identity changed", "IDENTITY_MISMATCH")
        return head, extents
    except BaseException:
        for extent in extents.values():
            os.close(extent.fd)
        raise


def seal_profile_extents(owner: CapacityCoordinator, key: str, expected: str, evidence_key: str, evidence_digest: str):
    """Q44/Q60: release temporary working files only after their evidence has a durable identity."""
    _digest("profile evidence", evidence_digest, key)
    head = campaign_head(owner.cartridge, key)
    if head is None:
        _transaction_reject(key, "profile extent manifest is missing")
    value = _profile_extent_manifest(head['value'], key)
    evidence = campaign_head(owner.cartridge, evidence_key)
    if evidence is None or evidence['digest'] != evidence_digest:
        _transaction_reject(key, 'profile evidence is absent or differs from its durable campaign record')
    references = evidence['value'].get('retained_manifests') if isinstance(evidence['value'], dict) else None
    if (not isinstance(references, list)
            or {'key': key, 'retained_digest': expected} not in references):
        _transaction_reject(key, 'profile evidence does not reference this exact retained manifest')
    if head["digest"] != expected or value['status'] != "RETAINED":
        _transaction_reject(key, "profile seal requires its exact retained predecessor", "IDEMPOTENCY_CONFLICT")
    if any(operation == head["value"]["operation_id"] for operation, _, _ in owner.active_claims()):
        _capacity_reject(key, "profile has an active next-transition claim", "CAPACITY_EXCEEDED", "retryable")
    return compare_campaign_head(owner, key, expected,
        {**value, "status": "SEALED", "evidence_key": evidence_key, "evidence_digest": evidence_digest})


def reclaim_profile_extents(owner: CapacityCoordinator, key: str, seal_digest: str):
    """Q53: remove only sealed synthetic extents whose exact identity remains recorded."""
    head = campaign_head(owner.cartridge, key)
    if head is None:
        _transaction_reject(key, "profile extent manifest is missing")
    value = _profile_extent_manifest(head['value'], key)
    if value.get("status") == "SEALED":
        if head["digest"] != seal_digest:
            _transaction_reject(key, "profile seal differs from the expected evidence", "IDEMPOTENCY_CONFLICT")
    elif value.get("status") in {"RECLAIMING", "RECLAIMED"}:
        if value.get("seal_digest") != seal_digest:
            _transaction_reject(key, "profile reclamation has another seal", "IDEMPOTENCY_CONFLICT")
    else:
        _transaction_reject(key, "unsealed profile extents remain retained", "INVALID_REQUEST")
    operation = value.get("operation_id")
    if (not isinstance(operation, str) or re.fullmatch(r"profile-[0-9a-f-]{36}", operation) is None
            or value.get("retention") != "TEMPORARY" or set(value.get("lengths", {})) - {"data", "state"}
            or set(value.get("identities", {})) != set(value.get("lengths", {}))):
        _transaction_reject(key, "profile reclamation manifest is malformed")
    if value["status"] == "RECLAIMED":
        return head
    # Root, generation and pin schemas name content objects, never transfer paths. Q25 journals
    # are the remaining durable authority that could retain this exact operation namespace.
    journals = [_load_transaction(owner.cartridge, path.stem)
                for path in sorted(_transactions_path(owner.cartridge).glob("*.json"))]
    referenced = any(operation.encode() in canonical_bytes(record) for record in journals)
    candidate = ReclaimableObject(operation, True, False, False, False, "TEMPORARY",
        bool(owner.active_claims()), referenced, referenced)
    if not is_reclaimable_object(candidate):
        _capacity_reject(key, "profile extents still have active claims or journal references",
                         "CAPACITY_EXCEEDED", "retryable")
    descriptors = []
    try:
        descriptors.append(os.open(owner.cartridge, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW))
        for name in ("transfers", operation):
            descriptors.append(os.open(name, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW, dir_fd=descriptors[-1]))
        directory_fd = descriptors[-1]
        for role, identity in value["identities"].items():
            try:
                descriptor = os.open(role + ".extent", os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK, dir_fd=directory_fd)
            except FileNotFoundError:
                if value["status"] == "RECLAIMING":
                    continue
                _transaction_reject(key, "sealed profile extent disappeared", "IDENTITY_MISMATCH")
            descriptors.append(descriptor)
            try:
                fcntl.flock(descriptor, fcntl.LOCK_EX | fcntl.LOCK_NB)
            except BlockingIOError:
                _capacity_reject(key, "profile extent still has an open reader or executor", "CAPACITY_EXCEEDED", "retryable")
            metadata = os.fstat(descriptor)
            if (not stat.S_ISREG(metadata.st_mode) or metadata.st_nlink != 1
                    or metadata.st_ino != identity["inode"] or metadata.st_size != identity["bytes"]):
                _transaction_reject(key, "sealed profile extent identity changed", "IDENTITY_MISMATCH")
        if value["status"] == "SEALED":
            head = compare_campaign_head(owner, key, head["digest"],
                {**value, "status": "RECLAIMING", "seal_digest": seal_digest})
            value = head["value"]
        def remove(claim):
            for role in sorted(value["identities"]):
                def unlink():
                    try:
                        metadata = os.stat(role + ".extent", dir_fd=directory_fd, follow_symlinks=False)
                        identity = value["identities"][role]
                        if (not stat.S_ISREG(metadata.st_mode) or metadata.st_nlink != 1
                                or metadata.st_ino != identity["inode"] or metadata.st_size != identity["bytes"]):
                            _transaction_reject(key, "profile extent changed before unlink", "IDENTITY_MISMATCH")
                        os.unlink(role + ".extent", dir_fd=directory_fd)
                    except FileNotFoundError:
                        pass
                execute_claimed_write(claim, unlink)
            execute_claimed_write(claim, lambda: os.fsync(directory_fd))
        _run_claimed_writes(owner, CapacityTransition(operation, "profile-reclamation",
            declared_writes=len(value["identities"]) + 1, write_bytes=(0,) * (len(value["identities"]) + 1)), remove)
        return compare_campaign_head(owner, key, head["digest"], {**value, "status": "RECLAIMED"})
    except OSError as error:
        _capacity_reject(key, f"profile extent reclamation failed: {error}", "CARTRIDGE_DISCONNECTED", "retryable")
    finally:
        for descriptor in reversed(descriptors):
            os.close(descriptor)


def _profile_tails(values, points, scale=1):
    ordered = sorted(values)
    return {'samples': len(ordered), 'minimum': ordered[0] / scale if ordered else None,
            'maximum': ordered[-1] / scale if ordered else None,
            'empirical_percentiles': {str(q): ordered[max(0, math.ceil(q * len(ordered)) - 1)] / scale
                for q in points} if ordered else {}, 'scope': 'EXACT_EMPIRICAL_ORDER_STATISTICS'}


def _profile_rates(intervals):
    result = _profile_tails([count * 1e9 / duration for count, duration in intervals], (.05, .5, .95))
    if result['samples'] < 20:
        result['empirical_percentiles'] = {}
        result['scope'] = 'MINIMUM_ONLY_CONSERVATIVE_BOUND; FEWER_THAN_20_INTERVALS'
    return result


def source_profile_trace(cartridge, traces, *, expected_data_writes, expected_data_reads, revalidation, data_offset=0,
                         has_state=True, record_base=0, expected_path=None,
                         expected_source_reads=0, source_state_bytes=0):
    """Q42/Q44/Q51: recompute source coverage, call tails and durable intervals from raw rows."""
    def reject(detail):
        _transaction_reject('source-profile', detail)
    def natural(value):
        return type(value) is int and value >= 0
    if (not isinstance(traces, list) or not traces or not natural(expected_data_writes) or not natural(expected_data_reads)
            or type(revalidation) is not bool or type(has_state) is not bool
            or not natural(data_offset) or not natural(record_base)
            or not natural(expected_source_reads) or not natural(source_state_bytes)):
        reject('source trace coverage request is malformed')
    phases = {name: {'calls': {}, 'transitions': [], 'source_transitions': [], 'verified_ranges': []} for name in
              ('FRESH_WRITE_READBACK', 'RESUME_VERIFY', 'RETAINED_REVALIDATION')}
    windows, active, pending_write, pending_read = [], None, None, None
    data_writes = host_writes = data_reads = native_reads = parser_reads = io_calls = process_reads = 0
    source_reads = source_state_reads = source_process_reads = source_ranges = request_state_bytes = 0
    source_started, pending_source, source_starts, source_offsets = None, None, {}, set()
    def finish_read(ended):
        nonlocal pending_read
        if pending_read is not None:
            if ended <= pending_read['started']:
                reject('verified source read has no positive interval')
            phases[pending_read['phase']]['verified_ranges'].append(
                (pending_read['bytes'], ended - pending_read['started']))
            pending_read = None
    for reference in traces:
        if not isinstance(reference, dict) or set(reference) != {'attempt', 'name', 'bytes', 'digest'}:
            reject('source trace reference is malformed')
        rows = verify_campaign_artifact(cartridge, reference['attempt'], reference['name'], reference['digest'],
            reference['bytes'], maximum_bytes=2097152, include_rows=True)['rows']
        for row in rows:
            kind = row.get('kind')
            if not isinstance(kind, str):
                reject('source trace record kind must be text')
            if kind == 'WINDOW_OPEN':
                if (active is not None or not natural(row.get('started_ns'))
                        or type(row.get('observer_pid')) is not int or row['observer_pid'] <= 0):
                    reject('source trace opens an overlapping or malformed window')
                active = {'started_ns': row['started_ns'], 'observer_pid': row['observer_pid'],
                          'before': row.get('device'), 'samples': [row.get('host')], 'max_io_end': row['started_ns']}
                continue
            if kind == 'HOST_SAMPLE':
                if active is not None:
                    active['samples'].append(row)
                continue
            if active is None:
                reject('source I/O or window end occurs outside an active window')
            if kind == 'WINDOW_CLOSE':
                ended = row.get('ended_ns')
                if (not natural(ended) or ended <= active['started_ns'] or ended < active['max_io_end']
                        or row.get('observer_pid') != active['observer_pid']):
                    reject('source trace closes an invalid process or time window')
                if pending_write is not None:
                    reject('source window ends before its data reaches a durable checkpoint')
                if pending_read is not None or pending_source is not None or source_started is not None:
                    reject('source window ends before its range verification boundary')
                before, after = active['before'], row.get('device')
                if (not isinstance(before, dict) or not isinstance(after, dict)
                        or before.get('path') != after.get('path')
                        or (expected_path is not None and before.get('path') != expected_path)):
                    reject('raw source window changed its bound physical path')
                counters = {}
                for field in ('device_read_bytes', 'device_write_bytes', 'device_read_operations'):
                    start_value, end_value = before.get(field), after.get(field)
                    if start_value is None or end_value is None:
                        counters[field] = None
                    elif not natural(start_value) or not natural(end_value) or end_value < start_value:
                        reject('raw source device counter is malformed or regressed')
                    else:
                        counters[field] = end_value - start_value
                samples = [sample for sample in active['samples'] + [row.get('host')] if isinstance(sample, dict)]
                if not samples or any(not natural(sample.get('time_ns')) or sample.get('pid') != active['observer_pid']
                                      or type(sample.get('thermal_state')) is not int
                                      or not 0 <= sample['thermal_state'] <= 3 for sample in samples):
                    reject('raw source host samples lack their process or time identity')
                times = sorted({max(active['started_ns'], min(ended, sample['time_ns'])) for sample in samples})
                gaps = [times[0] - active['started_ns'], ended - times[-1],
                        *(right - left for left, right in zip(times, times[1:]))]
                gap_before = 0 if not windows else active['started_ns'] - windows[-1]['ended_ns']
                if gap_before < 0:
                    reject('source windows overlap or use different monotonic clocks')
                windows.append({'started_ns': active['started_ns'], 'ended_ns': ended,
                    'observer_pid': active['observer_pid'], 'active_seconds': (ended - active['started_ns']) / 1e9,
                    'downtime_before_seconds': gap_before / 1e9, 'max_sampling_gap_seconds': max(gaps) / 1e9,
                    'thermal_states': sorted({sample['thermal_state'] for sample in samples}),
                    'device_counters': {'before': {key: before.get(key) for key in counters},
                                        'after': {key: after.get(key) for key in counters}}, 'counter_deltas': counters})
                active = None
                continue
            if kind == 'VERIFIED_PREFIX':
                if row.get('role') == 'source_data':
                    if (pending_source is None or row.get('offset') != pending_source['offset']
                            or row.get('length') != pending_source['bytes']
                            or row['length'] != min(TRANSFER_CHUNK_BYTES, expected_source_reads - row['offset'])
                            or not natural(row.get('time_ns')) or row['time_ns'] <= pending_source['started']):
                        reject('retained source verification does not cover its exact chunk reads')
                    if source_starts.get(row['offset'], -1) >= active['started_ns']:
                        reject('retained source chunk is duplicated within one measured window')
                    source_starts[row['offset']] = source_started
                    source_offsets.add(row['offset'])
                    source_ranges += 1
                    pending_source, source_started, request_state_bytes = None, None, 0
                    continue
                if (pending_read is None or row.get('offset') != pending_read['offset']
                        or row.get('length') != pending_read['bytes'] or not natural(row.get('time_ns'))):
                    reject('verified prefix does not cover its observed range reads')
                finish_read(row['time_ns'])
                continue
            if kind == 'SOURCE_BOUNDARY':
                boundary = row.get('source_boundary')
                if not isinstance(boundary, dict) or not natural(row.get('time_ns')):
                    reject('source checkpoint boundary is malformed')
                if 'offset' in boundary and not revalidation and boundary['offset'] != data_writes:
                    reject('source checkpoint includes unobserved data writes')
                if pending_write is not None:
                    reject('source checkpoint precedes its data durability fence')
                finish_read(row['time_ns'])
                continue
            phase, role = row.get('phase'), row.get('role')
            if (not isinstance(phase, str) or phase not in phases or not isinstance(role, str)
                    or role not in {'data', 'state', 'source_data', 'source_state'}
                    or (role == 'state' and not has_state)
                    or (revalidation and phase != 'RETAINED_REVALIDATION')
                    or (role.startswith('source_') and (revalidation or kind != 'read'))
                    or kind not in {'read', 'write', 'PARSER_READ', 'fsync', 'F_FULLFSYNC'}
                    or any(not natural(row.get(key)) for key in ('offset', 'requested_bytes', 'returned_bytes', 'started_ns', 'duration_ns'))
                    or row['returned_bytes'] > row['requested_bytes'] or row.get('success') is not True):
                reject('source trace contains malformed or failed I/O')
            io_calls += 1
            if row['started_ns'] < active['started_ns']:
                reject('source I/O starts before its measured window')
            active['max_io_end'] = max(active['max_io_end'], row['started_ns'] + row['duration_ns'])
            label = role + '.' + kind
            if role == 'state' and kind == 'write':
                label = ('state.record.write' if row['offset'] >= record_base else 'state.header.write')
            phases[phase]['calls'].setdefault(label, []).append(row['duration_ns'])
            if role == 'source_state':
                if row['offset'] == 0:
                    if source_started is not None or pending_source is not None:
                        reject('retained source checkpoint reads overlap another range')
                    source_started = row['started_ns']
                if source_started is None or row['offset'] != request_state_bytes:
                    reject('retained source checkpoint reads omit or reorder their bytes')
                request_state_bytes += row['returned_bytes']
                source_state_reads += row['returned_bytes']
            if role == 'source_data':
                if source_started is None or request_state_bytes != source_state_bytes:
                    reject('retained source read lacks its complete checkpoint observation')
                if pending_source is None:
                    if row['offset'] % TRANSFER_CHUNK_BYTES or not 0 <= row['offset'] < expected_source_reads:
                        reject('retained source read does not begin at a planned chunk')
                    pending_source = {'offset': row['offset'], 'bytes': 0, 'started': row['started_ns']}
                if row['offset'] != pending_source['offset'] + pending_source['bytes']:
                    reject('retained source chunk reads are discontinuous')
                pending_source['bytes'] += row['returned_bytes']
                source_reads += row['returned_bytes']
                count = row.get('process_diskio_read_bytes')
                if not natural(count):
                    reject('retained source read lacks its process counter observation')
                source_process_reads += count
            if kind == 'write':
                host_writes += row['returned_bytes']
                if role == 'data':
                    if revalidation or phase != 'FRESH_WRITE_READBACK' or row['offset'] != data_offset + data_writes:
                        reject('source data write coverage is discontinuous or occurs in a read-only phase')
                    data_writes += row['returned_bytes']
                    if pending_write is None:
                        pending_write = {'started': row['started_ns'], 'bytes': 0, 'phase': phase,
                                         'offset': row['offset'], 'read_bytes': 0}
                        if expected_source_reads:
                            source_start = source_starts.pop(row['offset'] - data_offset, None)
                            if source_start is None or source_start < active['started_ns']:
                                reject('destination write lacks its verified same-window source chunk')
                            pending_write['source_started'] = source_start
                    pending_write['bytes'] += row['returned_bytes']
            if role == 'data' and kind in {'read', 'PARSER_READ'}:
                data_reads += row['returned_bytes']
                if kind == 'read':
                    native_reads += row['returned_bytes']
                    if pending_write is not None:
                        if row['offset'] != pending_write['offset'] + pending_write['read_bytes']:
                            reject('source readback does not cover its pending write')
                        pending_write['read_bytes'] += row['returned_bytes']
                else:
                    if has_state:
                        reject('whole-source transfer contains an unexpected header parser read')
                    parser_reads += row['returned_bytes']
                if revalidation:
                    count = row.get('process_diskio_read_bytes')
                    if not natural(count):
                        reject('retained source read lacks its process counter sample')
                    process_reads += count
                if kind == 'read' and phase != 'FRESH_WRITE_READBACK':
                    if pending_read is None:
                        pending_read = {'started': row['started_ns'], 'offset': row['offset'], 'bytes': 0, 'phase': phase}
                    if row['offset'] != pending_read['offset'] + pending_read['bytes']:
                        reject('source verification range reads are discontinuous')
                    pending_read['bytes'] += row['returned_bytes']
            if kind == 'F_FULLFSYNC' and pending_write is not None and role == ('state' if has_state else 'data'):
                elapsed = row['started_ns'] + row['duration_ns'] - pending_write['started']
                if elapsed <= 0 or pending_write['read_bytes'] != pending_write['bytes']:
                    reject('durable source transition has no positive elapsed time')
                phases[pending_write['phase']]['transitions'].append((pending_write['bytes'], elapsed))
                if 'source_started' in pending_write:
                    elapsed = row['started_ns'] + row['duration_ns'] - pending_write['source_started']
                    if elapsed <= 0:
                        reject('source-to-durable transition has no positive interval')
                    phases[pending_write['phase']]['source_transitions'].append((pending_write['bytes'], elapsed))
                pending_write = None
    if (active is not None or not windows or pending_write is not None or data_writes != expected_data_writes
            or native_reads < expected_data_reads or (not has_state and parser_reads < expected_data_reads)):
        reject('source trace omits its complete windows or exact data writes')
    if (pending_source is not None or source_started is not None or source_starts
            or source_offsets != set(range(0, expected_source_reads, TRANSFER_CHUNK_BYTES))
            or source_state_reads != source_ranges * source_state_bytes):
        reject('source trace omits its exact retained-source working set or checkpoint reads')
    return {'data_write_bytes': data_writes, 'host_write_bytes': host_writes, 'data_read_bytes': data_reads,
        'source_read_bytes': source_reads, 'source_state_read_bytes': source_state_reads,
        'source_range_reads': source_ranges, 'process_source_read_bytes': source_process_reads,
        'process_data_read_bytes': process_reads, 'io_calls': io_calls,
        'diagnostic_call_union': _profile_tails((value for phase in phases.values() for values in phase['calls'].values()
                                        for value in values), (.5, .95, .99, 1.), 1e9),
        'diagnostic_flush_union': _profile_tails((value for phase in phases.values() for name, values in phase['calls'].items()
                                         if name.endswith(('.fsync', '.F_FULLFSYNC')) for value in values),
                                        (.5, .95, .99, 1.), 1e9),
        'phases': {name: {'calls': {kind: _profile_tails(values, (.5, .95, .99, 1.), 1e9)
                                   for kind, values in phase['calls'].items()},
                         'durable_chunk_bytes_per_second': _profile_rates(phase['transitions']),
                         'source_to_durable_chunk_bytes_per_second': _profile_rates(phase['source_transitions']),
                         'verified_range_bytes_per_second': _profile_rates(phase['verified_ranges'])}
                   for name, phase in phases.items()},
        'windows': windows, 'active_seconds': sum(window['active_seconds'] for window in windows),
        'downtime_seconds': sum(window['downtime_before_seconds'] for window in windows),
        'continuous': len(windows) == 1, 'interrupted_windows': len(windows) - 1,
        'max_in_window_sampling_gap_seconds': max(window['max_sampling_gap_seconds'] for window in windows)}


def composition_trace(cartridge, capture_key, *, expected_context, expected_result, range_plans,
                      source_sizes, checkpoint_shape, expected_contract):
    """Q42/Q60: assess sealed observations while preserving incomplete frontiers and unknowns."""
    def reject(detail):
        _transaction_reject(capture_key, detail)
    def natural(value):
        return type(value) is int and value >= 0
    head = campaign_head(cartridge, capture_key)
    capture = None if head is None else head['value']
    if not isinstance(capture, dict) or capture.get('context') != expected_context:
        reject('composition capture differs from its exact context')
    mode = capture.get('execution_mode')
    complete = capture.get('status') == 'CAPTURED'
    if (capture.get('status') not in {'CAPTURED', 'INCOMPLETE'} or mode not in {'FRESH', 'RESUME', None}
            or (complete and mode is None)):
        reject('composition statistics require sealed complete or explicitly incomplete evidence')
    if expected_context.get('capture_version') != '2-source-composition':
        reject('composition statistics require the capture version with every broker hold observed')
    operation_id = expected_context.get('operation_id')
    if not isinstance(operation_id, str) or re.fullmatch(r'op-[0-9a-f]{64}', operation_id) is None:
        reject('composition context lacks its canonical operation identity')
    owner = campaign_head(cartridge, 'source-compose-' + operation_id[3:])
    final = campaign_head(cartridge, 'source-compose-' + operation_id[3:] + '-complete')
    if complete and (owner is None or final is None or capture.get('ownership_digest') != owner['digest']
            or capture.get('composition_head') != final['digest']
            or expected_result != {**final['value'], 'composition_head': final['digest']}
            or capture.get('operation_result_digest') != digest_bytes(canonical_bytes(expected_result))):
        reject('composition capture differs from its committed owner or canonical result')
    binding, plan, recipe = (expected_contract[name] for name in ('binding', 'io_plan', 'recipe'))
    if (binding.get('operation_id') != operation_id
            or binding.get('recipe_digest') != digest_bytes(canonical_bytes(recipe))
            or binding.get('io_plan_digest') != digest_bytes(canonical_bytes(plan))
            or (owner is not None and any(owner['value'].get(name) != expected_contract[name]
                                         for name in ('binding', 'recipe', 'io_plan')))
            or (capture.get('owner_binding') is not None and capture['owner_binding'] != binding)
            or set(range_plans) != {'PREPASS', 'COMPOSE_WRITE'}):
        reject('composition capture or expected ranges lost their owner and plan binding')
    required = {segment['path'] for output in recipe['artifacts']
                for segment in output['segments'] if 'path' in segment}
    if (not isinstance(source_sizes, dict) or set(source_sizes) != required
            or any(not natural(size) for size in source_sizes.values())
            or not isinstance(checkpoint_shape, dict) or set(checkpoint_shape) != {'header_bytes', 'record_bytes'}
            or any(not natural(count) or count == 0 for count in checkpoint_shape.values())):
        reject('composition extent expectations lack their exact source and checkpoint geometry')
    def checkpoint_bytes(size):
        return checkpoint_shape['header_bytes'] + checkpoint_shape['record_bytes'] * ((size + TRANSFER_CHUNK_BYTES - 1) // TRANSFER_CHUNK_BYTES)
    output_sizes = {item['path']: item['size'] for item in plan['outputs']}
    phases = {name: {'calls': {}, 'failed_calls': {}, 'failed_ranges': 0,
                    'ranges': [], 'durable': [], 'io_bytes': {}, 'count': 0, 'peak': 0}
              for name in ('PREPASS', 'COMPOSE_WRITE')}
    expected = {name: iter(values) for name, values in range_plans.items()}
    waiting = {name: {} for name in phases}
    extents, active_ranges, fetched, pending, written, state_writes, retained, durable = {}, {}, {}, {}, {}, {}, {}, {}
    closed_outputs = set()
    markers, references, holds, hold_open, window, close, claim_count = {}, set(), [], None, None, None, None
    claims, max_io_end, samples, interruption = 0, 0, [], None
    def retained_range(item):
        return item['range_offset'] + item['range_length'] <= retained.get(item['output'], {}).get('verified', 0)
    def interval(start, end, count):
        if not natural(start) or not natural(end) or end <= start:
            reject('composition interval lacks positive monotonic duration')
        return (start, end, count)
    for reference in capture.get('traces', []):
        if (not isinstance(reference, dict) or set(reference) != {'attempt', 'name', 'bytes', 'digest'}
                or reference['attempt'] != capture_key or reference['name'] in references):
            reject('composition trace reference is malformed or repeated')
        references.add(reference['name'])
        rows = verify_campaign_artifact(cartridge, reference['attempt'], reference['name'], reference['digest'],
            reference['bytes'], maximum_bytes=2097152, include_rows=True)['rows']
        for row in rows:
            kind, phase = row.get('kind'), row.get('phase')
            if window is None:
                if kind != 'WINDOW_OPEN' or not natural(row.get('started_ns')):
                    reject('composition trace lacks its first exact window')
                window = row
                max_io_end = row['started_ns']
                samples.append(row.get('host'))
                continue
            if kind == 'WINDOW_INTERRUPTED' and any(row.get(field) is not None for field in ('device', 'host')):
                reject('interrupted composition invents unavailable native or host endpoints')
            if close is not None:
                if (not complete and kind == 'WINDOW_INTERRUPTED' and interruption is None
                        and close['kind'] == 'WINDOW_CLOSE' and row.get('error') == capture.get('error')
                        and isinstance(row.get('error'), dict) and natural(row.get('ended_ns'))
                        and row['ended_ns'] >= close['ended_ns']):
                    interruption = row
                    continue
                if close['kind'] == 'WINDOW_INTERRUPTED' or interruption is not None:
                    reject('composition trace contains execution after its interrupted window')
                if kind == 'CLAIM_ACCOUNTING_BOUNDARY' and claim_count is None and natural(row.get('claim_count')):
                    claim_count = row['claim_count']
                elif kind == 'CAPACITY_CLAIM' and claim_count is not None:
                    claims += 1
                else:
                    reject('composition trace contains execution after its native window')
                if not natural(row.get('time_ns')) or row['time_ns'] < close['ended_ns']:
                    reject('composition claim accounting precedes its closed native window')
                continue
            if kind in {'WINDOW_CLOSE', 'WINDOW_INTERRUPTED'}:
                if kind == 'WINDOW_INTERRUPTED':
                    if complete or not isinstance(row.get('error'), dict) or row['error'] != capture.get('error'):
                        reject('composition interruption differs from its incomplete capture')
                    interruption = row
                if complete and (active_ranges or pending or hold_open is not None):
                    reject('composition window ends before a range, hold or durable output boundary')
                interval(window['started_ns'], row.get('ended_ns'), 0)
                if row['ended_ns'] < max_io_end:
                    reject('composition native window ends before its observed execution')
                if kind == 'WINDOW_CLOSE':
                    samples.append(row.get('host'))
                close = row
                continue
            if kind == 'HOST_SAMPLE':
                samples.append(row)
                continue
            if kind == 'PHASE':
                if not natural(row.get('time_ns')) or row['time_ns'] < window['started_ns']:
                    reject('composition phase lacks its in-window monotonic observation')
                max_io_end = max(max_io_end, row['time_ns'])
                if phase == 'OUTPUT_COMMIT':
                    path = row.get('output')
                    initial = state_writes.get(path)
                    if (path not in output_sizes or path in closed_outputs or path in pending
                            or written.get(path, 0) != output_sizes[path]
                            or any(output == path for output, _ in fetched)
                            or (path not in written and (initial is None or initial['bytes'] <= 0
                                or initial['readback'] != initial['bytes'] or not initial['fenced']))):
                        reject('composition output commit differs from its exact durable frontier')
                    closed_outputs.add(path)
                if phase == 'COMPLETE':
                    if (final is None or 'complete' in markers or row.get('composition_head') != final['digest']
                            or closed_outputs != set(output_sizes)):
                        reject('composition completion marker differs from its committed final record')
                    markers['complete'] = row
                continue
            if kind in {'COMPOSITION_BINDING', 'OWNERSHIP'}:
                key = 'binding' if kind == 'COMPOSITION_BINDING' else 'ownership'
                if key in markers or (row.get('binding') != binding if key == 'binding' else
                        owner is None or row.get('digest') != owner['digest']
                        or row.get('mode') not in {'FRESH', 'RESUME'} or (mode is not None and row.get('mode') != mode)):
                    reject('composition trace owner marker differs or repeats')
                if key == 'ownership':
                    mode = row['mode']
                markers[key] = row
                continue
            if kind == 'EXTENT_BOUND':
                role, path = row.get('role'), row.get('path')
                key = (role, path)
                if (role not in {'source_data', 'source_state', 'output_data', 'output_state'} or key in extents
                        or not isinstance(path, str) or any(not natural(row.get(field)) for field in
                            ('offset', 'length', 'device', 'inode', 'allocated_bytes'))
                        or row.get('operation_id') != (binding['acquisition_operation_id'] if role.startswith('source_') else operation_id)):
                    reject('composition extent binding differs or repeats')
                size = (source_sizes if role.startswith('source_') else output_sizes).get(path)
                if size is None or row['length'] != (checkpoint_bytes(size) if role.endswith('_state') else size):
                    reject('composition extent differs from its admitted byte geometry')
                extents[key] = row
                continue
            if kind in {'HOLD_OPEN', 'HOLD_CLOSE'}:
                if not natural(row.get('time_ns')):
                    reject('composition hold lacks its monotonic observation')
                if kind == 'HOLD_OPEN':
                    if hold_open is not None:
                        reject('composition holds overlap')
                    hold_open = row
                else:
                    if (hold_open is None or hold_open.get('output') != row.get('output')
                            or hold_open.get('boundary') != row.get('boundary')):
                        reject('composition hold closes another output')
                    interval(hold_open['time_ns'], row['time_ns'], 0)
                    holds.append((hold_open['time_ns'], row['time_ns']))
                    hold_open = None
                continue
            if kind in {'RANGE_OPEN', 'RANGE_CLOSE'}:
                if phase not in phases or any(not natural(row.get(field)) for field in
                        ('range_offset', 'range_length', 'range_started_ns')) or not isinstance(row.get('output'), str):
                    reject('composition range identity is malformed')
                key = (phase, row['output'], row['range_offset'], row['range_started_ns'])
                coordinate = (row['output'], row['range_offset'])
                if kind == 'RANGE_OPEN':
                    if row['range_started_ns'] < window['started_ns']:
                        reject('composition range starts before its native window')
                    max_io_end = max(max_io_end, row['range_started_ns'])
                    limit = plan['prepass' if phase == 'PREPASS' else 'write']['range_concurrency']
                    while len(waiting[phase]) < limit:
                        item = next(expected[phase], None)
                        if item is None:
                            break
                        if mode == 'RESUME' and phase == 'COMPOSE_WRITE' and retained_range(item):
                            continue
                        point = (item['output'], item['range_offset'])
                        if point in waiting[phase]:
                            reject('expected composition ranges repeat an output coordinate')
                        waiting[phase][point] = item
                    item = waiting[phase].pop(coordinate, None)
                    if item is None or item['range_length'] != row['range_length'] or key in active_ranges:
                        reject('composition range differs from its exact recipe traversal')
                    spans = {}
                    for index, segment in enumerate(item['segments']):
                        if 'path' in segment:
                            data = extents.get(('source_data', segment['path']))
                            state = extents.get(('source_state', segment['path']))
                            if data is None or state is None:
                                reject('composition range lacks its bound original source extents')
                            start = segment['offset'] // TRANSFER_CHUNK_BYTES * TRANSFER_CHUNK_BYTES
                            end = min(data['length'], ((segment['offset'] + segment['length'] + TRANSFER_CHUNK_BYTES - 1) // TRANSFER_CHUNK_BYTES) * TRANSFER_CHUNK_BYTES)
                            spans[index] = {'expected': segment, 'state_bytes': 0, 'cursor': start,
                                            'verified': start, 'end': end, 'io_end': row['range_started_ns']}
                    active_ranges[key] = {'contract': item, 'spans': spans}
                    count = sum(point[0] == phase for point in active_ranges)
                    if count > limit:
                        reject('composition ranges exceed their declared concurrency')
                    phases[phase]['peak'] = max(phases[phase]['peak'], count)
                else:
                    opened = active_ranges.pop(key, None)
                    if (not complete and opened is not None and row.get('success') is False
                            and isinstance(row.get('error_type'), str) and row['error_type']):
                        interval(row['range_started_ns'], row.get('ended_ns'), 0)
                        if any(row['ended_ns'] < span['io_end'] for span in opened['spans'].values()):
                            reject('failed composition range closes before its observed I/O')
                        max_io_end = max(max_io_end, row['ended_ns'])
                        phases[phase]['failed_ranges'] += 1
                        continue
                    if (opened is None or row.get('success') is not True or row.get('returned_bytes') != row['range_length']
                            or any(span['verified'] != span['end'] or span['state_bytes'] != extents[
                                ('source_state', span['expected']['path'])]['length'] or row.get('ended_ns', -1) < span['io_end']
                                for span in opened['spans'].values())):
                        reject('composition range closes before its exact source verification')
                    phases[phase]['ranges'].append(interval(row['range_started_ns'], row.get('ended_ns'), row['range_length']))
                    max_io_end = max(max_io_end, row['ended_ns'])
                    phases[phase]['count'] += 1
                    if phase == 'COMPOSE_WRITE':
                        if coordinate in fetched:
                            reject('composition repeats an unwritten fetched range')
                        fetched[coordinate] = row
                continue
            if kind == 'OUTPUT_BOUNDARY':
                path = row.get('output')
                item = pending.pop(path, None)
                if (mode == 'RESUME' and item is None and path not in written
                        and phase == 'COMPOSE_WRITE' and path in output_sizes):
                    prefix = retained.get(path)
                    if (prefix is None or path in state_writes
                            or (prefix['verified'] == 0 and output_sizes[path] != 0)
                            or row.get('offset') != prefix['verified'] or prefix['read'] != prefix['verified']
                            or prefix['state_bytes'] != checkpoint_bytes(prefix['verified'])
                            or prefix.get('checkpoint_before_data', prefix['state_bytes']) != checkpoint_bytes(prefix['verified'])
                            or row.get('generation') != (prefix['verified'] + TRANSFER_CHUNK_BYTES - 1) // TRANSFER_CHUNK_BYTES
                            or not natural(row.get('generation')) or not isinstance(row.get('hash_state_digest'), str)
                            or re.fullmatch(r'blake3:[0-9a-f]{64}', row['hash_state_digest']) is None):
                        reject('resumed output boundary lacks its exact verified prefix and checkpoint')
                    if not natural(row.get('time_ns')) or row['time_ns'] < prefix['io_end']:
                        reject('resumed output boundary precedes its observed prefix verification')
                    prefix['ended_ns'] = row['time_ns']
                    max_io_end = max(max_io_end, row['time_ns'])
                    written[path] = prefix['verified']
                    durable[path] = prefix['verified']
                    continue
                source = None if item is None else fetched.pop((path, item['offset']), None)
                if (phase != 'COMPOSE_WRITE' or item is None or source is None
                        or row.get('offset') != written.get(path) or source['range_length'] != item['bytes']
                        or item['readback'] != item['bytes'] or not item['data_sync'] or not item['state_sync']
                        or not natural(row.get('generation')) or not isinstance(row.get('hash_state_digest'), str)
                        or re.fullmatch(r'blake3:[0-9a-f]{64}', row['hash_state_digest']) is None):
                    reject('composition output checkpoint lacks its exact fetched, readback and synchronized range')
                if not natural(row.get('time_ns')) or row['time_ns'] < item['io_end']:
                    reject('composition output checkpoint precedes its observed I/O')
                if item['io_start'] < source['range_started_ns']:
                    reject('composition output I/O starts before its fetched range')
                max_io_end = max(max_io_end, row['time_ns'])
                durable[path] = row['offset']
                phases['COMPOSE_WRITE']['durable'].append(interval(source['range_started_ns'], row['time_ns'], item['bytes']))
                continue
            role = row.get('role')
            if role == 'output_data' and kind == 'VERIFIED_PREFIX':
                path = row.get('path')
                prefix = retained.get(path)
                extent = extents.get((role, path))
                count = 0 if prefix is None or extent is None else min(TRANSFER_CHUNK_BYTES, extent['length'] - prefix['verified'])
                if (mode != 'RESUME' or prefix is None or path in written or count <= 0 or phase != 'COMPOSE_WRITE'
                        or row.get('offset') != extent['offset'] + prefix['verified'] or row.get('length') != count
                        or prefix['read'] != prefix['verified'] + count or not natural(row.get('time_ns'))
                        or row['time_ns'] < prefix['io_end']):
                    reject('resumed output prefix lacks its exact preceding chunk read')
                prefix['verified'] += count
                prefix['io_end'] = row['time_ns']
                max_io_end = max(max_io_end, row['time_ns'])
                continue
            if role in {'source_data', 'source_state'} and kind in {'read', 'VERIFIED_PREFIX'}:
                key = (phase, row.get('output'), row.get('range_offset'), row.get('range_started_ns'))
                opened = active_ranges.get(key)
                span = None if opened is None else opened['spans'].get(row.get('span'))
                if (span is None or row.get('range_length') != opened['contract']['range_length']
                        or (row.get('input'), row.get('source_offset'), row.get('source_length')) !=
                           (span['expected']['path'], span['expected']['offset'], span['expected']['length'])):
                    reject('composition source span differs from the exact recipe traversal')
                extent = extents[(role, row['input'])]
                if kind == 'VERIFIED_PREFIX':
                    count = min(TRANSFER_CHUNK_BYTES, span['end'] - span['verified'])
                    if (role != 'source_data' or count <= 0 or row.get('offset') != extent['offset'] + span['verified']
                            or row.get('length') != count or span['cursor'] != span['verified'] + count
                            or not natural(row.get('time_ns')) or row['time_ns'] < span['io_end']):
                        reject('composition source prefix lacks its exact chunk read')
                    span['verified'] += count
                    span['io_end'] = row['time_ns']
                    continue
            elif role not in {'output_data', 'output_state'} or kind not in {'read', 'write', 'fsync', 'F_FULLFSYNC'}:
                reject('composition trace has an unknown execution observation')
            if (phase not in phases or kind not in {'read', 'write', 'fsync', 'F_FULLFSYNC'}
                    or type(row.get('success')) is not bool or (complete and not row['success'])
                    or any(not natural(row.get(field)) for field in
                        ('offset', 'requested_bytes', 'returned_bytes', 'started_ns', 'duration_ns'))
                    or row['returned_bytes'] > row['requested_bytes'] or row['started_ns'] < window['started_ns']):
                reject('composition I/O is malformed, failed or outside its exact window')
            max_io_end = max(max_io_end, row['started_ns'] + row['duration_ns'])
            label = role + '.' + kind
            if role.startswith('source_'):
                if kind != 'read' or row['started_ns'] < key[3]:
                    reject('composition source I/O starts before its observed range or writes an original')
            else:
                path = row.get('path')
                extent = extents.get((role, path))
                if (extent is None or phase != 'COMPOSE_WRITE' or row['offset'] < extent['offset']
                        or row['offset'] + row['returned_bytes'] > extent['offset'] + extent['length']):
                    reject('composition output I/O differs from its bound extent')
                if path in closed_outputs:
                    reject('composition output I/O follows its committed output')
            if not row['success']:
                if row['returned_bytes'] != 0 or not isinstance(row.get('error_type'), str) or not row['error_type']:
                    reject('failed composition I/O reports bytes or lacks its observed exception')
                phases[phase]['failed_calls'].setdefault(label + ':' + row['error_type'], []).append(row['duration_ns'])
                if role.startswith('source_'):
                    span['io_end'] = max(span['io_end'], row['started_ns'] + row['duration_ns'])
                continue
            phases[phase]['calls'].setdefault(label, []).append(row['duration_ns'])
            phases[phase]['io_bytes'][label] = phases[phase]['io_bytes'].get(label, 0) + row['returned_bytes']
            if role.startswith('source_'):
                if role == 'source_state':
                    if row['offset'] != extent['offset'] + span['state_bytes'] or span['cursor'] != span['verified']:
                        reject('composition source checkpoint read is discontinuous')
                    span['state_bytes'] += row['returned_bytes']
                else:
                    if (span['state_bytes'] != extents[('source_state', row['input'])]['length']
                            or row['offset'] != extent['offset'] + span['cursor']
                            or span['cursor'] + row['returned_bytes'] > min(span['end'], span['verified'] + TRANSFER_CHUNK_BYTES)):
                        reject('composition source chunk lacks its complete checkpoint or contiguous read')
                    span['cursor'] += row['returned_bytes']
                span['io_end'] = max(span['io_end'], row['started_ns'] + row['duration_ns'])
                continue
            if role == 'output_data' and kind == 'write':
                offset = written.get(path, 0)
                if row['offset'] != extent['offset'] + offset:
                    reject('composition output writes are discontinuous')
                item = pending.setdefault(path, {'offset': offset, 'bytes': 0, 'readback': 0, 'data_sync': False, 'state_sync': False,
                                                 'io_start': row['started_ns'], 'io_end': 0})
                item['data_sync'] = item['state_sync'] = False
                item['checkpoint_parts'] = set()
                item['bytes'] += row['returned_bytes']
                written[path] = offset + row['returned_bytes']
            elif role == 'output_data' and kind == 'read':
                item = pending.get(path)
                if mode == 'RESUME' and item is None and path not in written:
                    prefix = retained.get(path)
                    if (prefix is None or prefix['state_bytes'] < checkpoint_shape['header_bytes']
                            or row['offset'] != extent['offset'] + prefix['read']
                            or prefix['read'] + row['returned_bytes'] > min(extent['length'], prefix['verified'] + TRANSFER_CHUNK_BYTES)
                            or row['started_ns'] < prefix['io_end']):
                        reject('resumed output read lacks its preceding checkpoint and contiguous prefix')
                    prefix.setdefault('checkpoint_before_data', prefix['state_bytes'])
                    prefix['read'] += row['returned_bytes']
                    prefix['io_end'] = row['started_ns'] + row['duration_ns']
                    continue
                if (item is None or row['offset'] != extent['offset'] + item['offset'] + item['readback']
                        or item['readback'] + row['returned_bytes'] > item['bytes']):
                    reject('composition output readback lacks its observed write')
                item['readback'] += row['returned_bytes']
            elif role == 'output_state' and kind == 'write':
                previous = state_writes.get(path)
                if path not in pending and (path in written
                        or row['offset'] + row['returned_bytes'] > extent['offset'] + checkpoint_shape['header_bytes']
                        or (previous is None and row['offset'] != extent['offset'])
                        or (previous is not None and (previous['readback']
                            or row['offset'] != previous['offset'] + previous['bytes']))):
                    reject('composition checkpoint write lacks its initializing header or synchronized output range')
                if previous is not None and previous['readback'] != previous['bytes']:
                    if previous['readback'] or row['offset'] != previous['offset'] + previous['bytes']:
                        reject('composition checkpoint write precedes its earlier readback')
                    previous['bytes'] += row['returned_bytes']
                else:
                    state_writes[path] = {'offset': row['offset'], 'bytes': row['returned_bytes'], 'readback': 0}
                state_writes[path]['fenced'] = False
                if path in pending:
                    pending[path]['state_sync'] = False
                    if not pending[path]['data_sync']:
                        reject('composition checkpoint write precedes its synchronized output data')
                    if row['returned_bytes']:
                        pending[path]['checkpoint_parts'].add('header' if row['offset'] <
                            extent['offset'] + checkpoint_shape['header_bytes'] else 'record')
            elif role == 'output_state' and kind == 'read' and path in state_writes:
                previous = state_writes[path]
                if row['offset'] != previous['offset'] + previous['readback']:
                    reject('composition checkpoint readback is discontinuous')
                previous['readback'] += row['returned_bytes']
            elif role == 'output_state' and kind == 'read' and mode == 'RESUME' and path not in written:
                prefix = retained.setdefault(path, {'state_bytes': 0, 'read': 0, 'verified': 0,
                    'started_ns': row['started_ns'], 'io_end': 0})
                if row['offset'] != extent['offset'] + prefix['state_bytes'] or row['started_ns'] < prefix['io_end']:
                    reject('resumed output checkpoint prefix is discontinuous')
                prefix['state_bytes'] += row['returned_bytes']
                prefix['io_end'] = row['started_ns'] + row['duration_ns']
            elif role == 'output_state' and kind == 'F_FULLFSYNC':
                previous = state_writes.get(path)
                if previous is None or previous['readback'] != previous['bytes']:
                    reject('composition checkpoint sync lacks its exact write and readback')
                if path in pending:
                    if not pending[path]['data_sync'] or pending[path]['checkpoint_parts'] != {'header', 'record'}:
                        reject('composition checkpoint sync lacks data durability or a later checkpoint write')
                    pending[path]['state_sync'] = True
                previous['fenced'] = True
            elif kind == 'F_FULLFSYNC' and path in pending:
                item = pending[path]
                item['data_sync'] = item['readback'] == item['bytes']
            if path in pending:
                pending[path]['io_start'] = min(pending[path]['io_start'], row['started_ns'])
                pending[path]['io_end'] = max(pending[path]['io_end'], row['started_ns'] + row['duration_ns'])
    if close is None or not references or (complete and (active_ranges or pending or fetched
            or claim_count != claims or set(markers) != {'binding', 'ownership', 'complete'})):
        reject('composition trace omits its complete window, owner, claims or output frontier')
    if not complete:
        if (capture.get('operation_state') == 'SUCCEEDED'
                or ((extents or 'ownership' in markers or 'complete' in markers) and 'binding' not in markers)
                or (('complete' in markers or any(role.startswith('output_') for role, _ in extents)
                     or capture.get('execution_mode') is not None) and 'ownership' not in markers)
                or (capture.get('owner_binding') is not None and 'binding' not in markers)
                or (capture.get('ownership_digest') is not None and ('ownership' not in markers
                    or capture['ownership_digest'] != markers['ownership']['digest']))
                or (capture.get('composition_head') is not None and ('complete' not in markers
                    or capture['composition_head'] != markers['complete']['composition_head']))
                or (claim_count is not None and claims > claim_count)
                or (close['kind'] == 'WINDOW_CLOSE' and interruption is None and claim_count != claims)):
            reject('incomplete composition metadata differs from its observed owner, completion or claims')
    for phase, name in (('PREPASS', 'prepass'), ('COMPOSE_WRITE', 'write')):
        if not complete:
            continue
        if mode == 'FRESH':
            if waiting[phase] or next(expected[phase], None) is not None or phases[phase]['count'] != plan[name]['range_calls']:
                reject('composition trace omits exact fresh recipe ranges')
            for role in ('source_data', 'source_state'):
                if phases[phase]['io_bytes'].get(role + '.read', 0) != plan[name][role + '_read_bytes']:
                    reject('composition source reads differ from the complete fresh plan')
        elif phase == 'PREPASS':
            if phases[phase]['count'] or phases[phase]['io_bytes']:
                reject('resumed ownership unexpectedly repeats its original prepass')
        elif any(not retained_range(item) for group in (waiting[phase].values(), expected[phase]) for item in group):
            reject('resumed composition omits an unverified recipe suffix')
    for item in plan['outputs']:
        if complete and written.get(item['path'], 0) != item['size']:
            reject('composition output frontier omits its exact output shape')
    before, after = window.get('device'), close.get('device')
    first, last = window.get('host'), close.get('host')
    if not isinstance(before, dict) or before.get('path') != expected_context.get('path') or not isinstance(first, dict):
        reject('composition opening native or host identity differs from its capture')
    if close['kind'] == 'WINDOW_CLOSE':
        observed_windows = {'native_window': {'before': before, 'after': after},
                            'host_window': {'before': first, 'after': last},
                            'duration_seconds': (close['ended_ns'] - window['started_ns']) / 1e9}
        if (not isinstance(after, dict) or before.get('path') != after.get('path') or not isinstance(last, dict)
                or any(capture.get(field) != value for field, value in observed_windows.items()
                       if interruption is None or capture.get(field) is not None)):
            reject('composition native or host window differs from its retained capture')
    if close['kind'] == 'WINDOW_INTERRUPTED' and any(capture.get(field) is not None
            for field in ('native_window', 'host_window', 'duration_seconds')):
        reject('interrupted composition invents unavailable native or host endpoints')
    if type(first.get('pid')) is not int or first['pid'] <= 0:
        reject('composition host window lacks its positive process identity')
    if any(not isinstance(sample, dict) or not natural(sample.get('time_ns')) or sample.get('pid') != first.get('pid')
            or type(sample.get('thermal_state')) is not int or not 0 <= sample['thermal_state'] <= 3 for sample in samples):
        reject('composition host samples lost their process, thermal or monotonic identity')
    counters = {}
    for label, start, end in [('device', before, after), ('process', first, last)]:
        fields = ('device_read_bytes', 'device_write_bytes', 'device_read_operations') if label == 'device' else (
            'process_diskio_read_bytes', 'process_diskio_written_bytes')
        for field in fields:
            left, right = start.get(field), None if end is None else end.get(field)
            if left is None or right is None:
                counters[field] = None
            elif not natural(left) or not natural(right) or right < left:
                reject('composition global device or process counters regress')
            else:
                counters[field] = right - left
    times = sorted({max(window['started_ns'], min(close['ended_ns'], sample['time_ns'])) for sample in samples})
    gaps = [times[0] - window['started_ns'], close['ended_ns'] - times[-1],
            *(right - left for left, right in zip(times, times[1:]))]
    if any(left < window['started_ns'] or right > close['ended_ns'] for left, right in holds):
        reject('composition hold exceeds its measured native window')
    if hold_open is not None and not window['started_ns'] <= hold_open['time_ns'] <= close['ended_ns']:
        reject('unfinished composition hold exceeds its observed window')
    def active_intervals(intervals):
        result = []
        for start, end, count in intervals:
            duration = end - start - sum(max(0, min(end, right) - max(start, left)) for left, right in holds)
            if duration <= 0:
                reject('composition interval has no active duration after observed holds')
            if count:
                result.append((count, duration))
        return result
    reports = {phase: {'io_bytes': values['io_bytes'], 'range_calls': values['count'], 'peak_open_ranges': values['peak'],
        'failed_ranges': values['failed_ranges'],
        'failed_calls': {label: _profile_tails(durations, (.5, .95, .99, 1.), 1e9) for label, durations in values['failed_calls'].items()},
        'calls': {label: _profile_tails(durations, (.5, .95, .99, 1.), 1e9) for label, durations in values['calls'].items()},
        'range_bytes_per_active_second': None if hold_open is not None else _profile_rates(active_intervals(values['ranges'])),
        'source_to_durable_bytes_per_active_second': None if hold_open is not None else _profile_rates(active_intervals(values['durable']))}
        for phase, values in phases.items()}
    retained = {path: prefix for path, prefix in retained.items() if 'ended_ns' in prefix}
    return {'status': 'RECOMPUTED_RAW' if complete else 'RECOMPUTED_INCOMPLETE_RAW',
        'capture_status': capture['status'], 'captured_operation_state': capture.get('operation_state'),
        'capture_digest': head['digest'], 'ownership_digest': markers.get('ownership', {}).get('digest'),
        'completion_record_observed': 'complete' in markers, 'execution_mode': mode,
        'scope': (('FRESH' if mode == 'FRESH' else 'RESUMED') if complete else 'INCOMPLETE') + '_OBSERVATIONS_ONLY; QUALIFICATION_NOT_RUN', 'phases': reports,
        'frontiers': {'durable_output': durable, 'written_output': written, 'fetched_ranges': len(fetched),
            'open_ranges': len(active_ranges), 'pending_output_bytes': sum(item['bytes'] for item in pending.values()),
            'unfenced_checkpoints': sum(not item['fenced'] for item in state_writes.values())},
        'retained_output': {'verified_bytes': sum(prefix['verified'] for prefix in retained.values()),
            'checkpoint_read_bytes': sum(prefix['state_bytes'] for prefix in retained.values()),
            'output_frontiers': {path: prefix['verified'] for path, prefix in retained.items()},
            'verification_bytes_per_active_second': None if hold_open is not None else _profile_rates(active_intervals([
                interval(prefix['started_ns'], prefix['ended_ns'], prefix['verified']) for prefix in retained.values()
                if prefix['verified'] and 'ended_ns' in prefix]))},
        'wall_seconds': (close['ended_ns'] - window['started_ns']) / 1e9,
        'hold_seconds': sum(right - left for left, right in holds) / 1e9,
        'active_seconds': None if hold_open is not None else (close['ended_ns'] - window['started_ns'] - sum(right - left for left, right in holds)) / 1e9,
        'open_hold': hold_open, 'hold_scope': 'CLOSED_OBSERVED_HOLDS_ONLY',
        'max_sampling_gap_seconds': max(gaps) / 1e9, 'thermal_states': sorted({sample['thermal_state'] for sample in samples}),
        'global_counter_deltas': counters, 'counter_scope': 'PROCESS_AND_SHARED_DEVICE; NOT_PER_RANGE_OR_PATH',
        'cache_classification': 'UNCONTROLLED; NOT_COLD_PROOF',
        'claim_scope': capture.get('claim_scope'), 'issued_claim_count': claim_count if claim_count == claims else None,
        'claim_accounting': {'declared_count': claim_count, 'recorded_count': claims,
                             'complete': claim_count is not None and claim_count == claims},
        'profile_inputs': {'context': expected_context, 'composition': binding, 'io_plan': plan,
            'host_memory_bytes': first.get('host_memory_bytes'),
            'source_extents': {path: {field: value.get(field) for field in ('length', 'allocated_bytes',
                'uncached_request', 'cache_flags_before', 'cache_flags_after')}
                for (role, path), value in extents.items() if role == 'source_data'}},
        'instrumentation_scope': capture.get('instrumentation_scope')}


def storage_profile(binding, patterns, observations, *, expected_binding, revalidations=None):
    """Q41-Q44: assess independent read/write/flush observations for exact plan patterns."""
    def reject(object_id, detail):
        raise CassetteError('PROVENANCE_VIOLATION', str(object_id), 'Q41-Q44: exact storage profile', 'terminal', detail)
    def number(value, field, *, integer=False, positive=False, maximum=None):
        if (type(value) not in ({int} if integer else {int, float})
                or not math.isfinite(value) or value < 0 or (positive and value == 0)
                or (maximum is not None and value > maximum)):
            reject(field, 'measurement has an invalid type, unit count or range')
        return value
    if binding != expected_binding or not {'drive', 'host', 'path', 'operation', 'plan'} <= binding.keys():
        reject('profile', 'drive, host, path, operation or plan identity differs')
    plan = binding['plan'] if isinstance(binding['plan'], dict) else {}
    if plan.get('executor') == 'SOURCE_BYTE_COMPOSITION':
        if len(patterns) != 1 or len(observations) != 1:
            reject('composition', 'one exact composition capture and plan are required')
        observed, pattern = observations[0], patterns[0]
        if not isinstance(observed, dict) or not isinstance(pattern, dict) or not isinstance(binding['path'], dict):
            reject('composition', 'composition observations, plan and native path must be objects')
        inputs = observed.get('profile_inputs', {})
        if not isinstance(inputs, dict) or not isinstance(inputs.get('context'), dict) or not isinstance(inputs.get('composition'), dict):
            reject('composition', 'composition profile lacks its decoded native and original-proof inputs')
        context = inputs.get('context', {})
        if (observed.get('status') != 'RECOMPUTED_RAW' or observed.get('capture_status') != 'CAPTURED'
                or observed.get('canonical_operation_state') != 'SUCCEEDED' or observed.get('execution_mode') != 'FRESH'
                or observed.get('completion_record_observed') is not True or observed.get('open_hold') is not None):
            reject('composition', 'qualification requires a complete fresh canonical composition')
        if (pattern != plan.get('io_plan') or pattern != inputs.get('io_plan')
                or plan.get('composition') != inputs.get('composition')
                or inputs['composition'].get('io_plan_digest') != digest_bytes(canonical_bytes(pattern))
                or inputs['composition'].get('operation_id') != binding['operation']
                or context.get('operation_id') != binding['operation'] or context.get('path') != binding['path']
                or binding['drive'] != binding['path'].get('volume_uuid')
                or binding['host'] != binding['path'].get('host')):
            reject('composition', 'capture, original proof, operation or plan binding differs')
        memory = number(inputs.get('host_memory_bytes'), 'composition host memory bytes', integer=True, positive=True)
        if plan.get('host_memory_bytes') != memory:
            reject('cache', 'host memory differs from the captured native observation')
        working_set = pattern.get('source_working_set', {})
        if not isinstance(working_set, dict):
            reject('cache', 'composition source working set must be an object')
        source_bytes = number(working_set.get('data_bytes'), 'distinct composition source bytes', integer=True)
        number(working_set.get('state_bytes'), 'distinct composition checkpoint bytes', integer=True)
        extents = inputs.get('source_extents', {})
        if not isinstance(extents, dict):
            reject('cache', 'composition source extent observations must be an object')
        for extent in extents.values():
            if (not isinstance(extent, dict) or context.get('source_data_cache_policy') != 'UNCACHED_REQUESTED'
                    or extent.get('uncached_request') is not True
                    or any(type(extent.get(field)) is not int or extent[field] < 0
                           for field in ('cache_flags_before', 'cache_flags_after'))
                    or extent['cache_flags_before'] == extent['cache_flags_after']):
                reject('cache', 'composition lacks its observed uncached source descriptor request')
        if source_bytes and not extents:
            reject('cache', 'composition source working set lacks its bound extents')
        if sum(number(extent.get('length'), 'composition source extent length', integer=True)
               for extent in extents.values()) < source_bytes:
            reject('cache', 'composition source extents omit the distinct working set')
        counters = observed.get('global_counter_deltas', {})
        if not isinstance(counters, dict):
            reject('composition', 'composition global counters must be an object')
        for field in ('process_diskio_written_bytes', 'device_write_bytes'):
            number(counters.get(field), field, integer=True)
        cache = {'classification': 'WITHIN_HOST_MEMORY', 'source_bytes': source_bytes,
                 'host_memory_bytes': memory, 'checkpoint_bytes': working_set['state_bytes'],
                 'counter_scope': 'PROCESS_AND_SHARED_DEVICE; NOT_PER_RANGE_OR_PATH',
                 'per_read_attribution': 'NOT_ESTABLISHED',
                 'descriptor_policy': 'UNCACHED_REQUEST_OBSERVED' if source_bytes else 'NOT_APPLICABLE_NO_SOURCE_DATA'}
        if source_bytes > memory:
            minimum = source_bytes - memory
            allocated = sum(number(extent.get('allocated_bytes'), 'allocated composition source bytes', integer=True)
                            for extent in extents.values())
            if (allocated < source_bytes or min(number(counters.get(field), field, integer=True)
                    for field in ('process_diskio_read_bytes', 'device_read_bytes')) < minimum):
                reject('cache', 'composition lacks its distinct cache-crossing and physical I/O observations')
            cache.update(classification='MIXED_CACHE_SOURCE_WINDOW_WITH_PHYSICAL_IO',
                minimum_bytes_beyond_host_memory=minimum, retained_allocated_source_bytes=allocated,
                process_accounted_read_bytes=counters['process_diskio_read_bytes'],
                shared_device_read_bytes=counters['device_read_bytes'])
        reports = {}
        if not isinstance(observed.get('phases'), dict) or set(observed['phases']) != {'PREPASS', 'COMPOSE_WRITE'}:
            reject('composition', 'composition phase coverage differs from its executor')
        for name, values in observed['phases'].items():
            field = 'source_to_durable_bytes_per_active_second' if name == 'COMPOSE_WRITE' else 'range_bytes_per_active_second'
            if (not isinstance(values, dict) or not isinstance(values.get('calls'), dict)
                    or not isinstance(values.get(field), dict)
                    or not isinstance(values[field].get('empirical_percentiles'), dict)):
                reject('composition', 'composition phase calls or interval statistics are malformed')
            rate = values[field]
            calls = values['calls']
            samples = number(rate.get('samples'), 'composition interval samples', integer=True)
            lower = (number(rate['empirical_percentiles'].get('0.05', rate.get('minimum')),
                            'composition phase throughput lower bound') if samples else None)
            latencies, count = [], 0
            for call in calls.values():
                if not isinstance(call, dict) or not isinstance(call.get('empirical_percentiles'), dict):
                    reject('composition', 'composition call statistics are malformed')
                count += number(call.get('samples'), 'composition I/O call samples', integer=True, positive=True)
                latencies.append(number(call['empirical_percentiles'].get('0.99', call.get('maximum')),
                                        'composition call latency upper bound'))
            reports[name] = {'observations': values, 'io_calls': count,
                'operation_bounds': {'scope': 'OBSERVED_EXECUTOR_PHASE; CONSERVATIVE_LOW_SAMPLE_BOUNDS',
                    'throughput_p05_lower_bound_bytes_per_second': lower,
                    'io_latency_p99_upper_bound_seconds': max(latencies) if latencies else None}}
        wall = number(observed.get('wall_seconds'), 'composition wall seconds', positive=True)
        hold = number(observed.get('hold_seconds'), 'composition hold seconds', maximum=wall)
        thermal = observed.get('thermal_states')
        if not isinstance(thermal, list) or not thermal or any(type(value) is not int or value not in range(4) for value in thermal):
            reject('composition', 'composition thermal states are unavailable or invalid')
        return {'binding': binding, 'status': 'PASS', 'patterns_digest': digest_bytes(canonical_bytes(patterns)),
            'capture_digest': _digest('composition capture', observed.get('capture_digest'), 'composition'),
            'source_phases': reports, 'cache': cache,
            'active_seconds': number(observed.get('active_seconds'), 'composition active seconds', positive=True, maximum=wall),
            'wall_seconds': wall, 'hold_seconds': hold, 'thermal_states': thermal,
            'max_sampling_gap_seconds': number(observed.get('max_sampling_gap_seconds'), 'composition sampling gap', maximum=wall),
            'global_counter_deltas': counters,
            'statistic_scope': 'EXACT_CAPTURED_COMPOSITION; NO_PHASE_RELABELING_OR_PER_PATH_COUNTER_ATTRIBUTION'}
    if not patterns or len(patterns) != len(observations):
        reject('profile', 'profile observation coverage is incomplete')
    for pattern, observed in zip(patterns, observations, strict=True):
        if observed.get('pattern') != pattern or observed.get('binding') != binding:
            reject('profile', 'observation differs from the exact plan pattern')
        for field in ('read_bytes', 'write_bytes'):
            number(pattern.get(field), field, integer=True)
        for field in ('host_write_bytes', 'device_write_bytes', 'errors'):
            number(observed.get(field), field, integer=True)
        number(observed.get('duration_seconds'), 'duration seconds', positive=True)
        for field in ('read_seconds', 'write_seconds', 'flush_seconds'):
            number(observed.get(field), field, maximum=observed['duration_seconds'])
        if (observed.get('errors') != 0 or observed.get('readback_ok') is not True
                or observed.get('flush_ok') is not True or observed.get('duration_seconds', 0) <= 0):
            reject('profile', 'readback, flush, error or timing evidence failed')
        if observed.get('host_write_bytes', -1) < pattern.get('write_bytes', 0):
            reject('profile', 'observed host writes omit planned writes')
        if observed.get('device_write_bytes') is None:
            reject('profile', 'physical write observation is unavailable')
    latencies = sorted(x['duration_seconds'] for x in observations)
    def percentile(values, q):
        return values[max(0, math.ceil(q * len(values)) - 1)]
    throughput = sorted((p.get('read_bytes', 0) + p.get('write_bytes', 0)) / o['duration_seconds']
                        for p, o in zip(patterns, observations, strict=True))
    for value in throughput:
        number(value, 'derived throughput bytes per second')
    result = {"binding": binding, "status": "PASS", "patterns_digest": digest_bytes(canonical_bytes(patterns)),
            "throughput_bytes_per_second": {str(q): percentile(throughput, q) for q in (.05, .5, .95)},
            "latency_seconds": {str(q): percentile(latencies, q) for q in (.5, .95, .99, 1.)},
            "host_write_bytes": sum(x['host_write_bytes'] for x in observations),
            "device_write_bytes": sum(x['device_write_bytes'] for x in observations)}
    if 'cache_crossing_required' not in plan:
        return result
    for pattern, observed in zip(patterns, observations, strict=True):
        if number(observed.get('observed_data_write_bytes'), 'source data writes', integer=True) != pattern['write_bytes']:
            reject('profile', 'source data writes do not cover the exact plan; state writes cannot replace them')
    retained_source = plan.get('source_storage') == 'CARTRIDGE_RETAINED'
    if retained_source:
        for pattern, observed in zip(patterns, observations, strict=True):
            if (number(pattern.get('source_read_bytes'), 'planned retained-source bytes', integer=True) != pattern['write_bytes']
                    or number(observed.get('observed_source_read_bytes'), 'retained-source reads', integer=True) < pattern['source_read_bytes']
                    or number(observed.get('source_allocated_bytes'), 'retained-source allocated bytes', integer=True) < pattern['source_read_bytes']):
                reject('profile', 'same-cartridge source reads or allocation omit the exact artifact')
            statistics = observed.get('trace_statistics', {})
            number(observed.get('observed_source_state_read_bytes'), 'retained-source checkpoint reads', integer=True)
            intervals = sum(number(phase.get('source_to_durable_chunk_bytes_per_second', {}).get('samples'),
                                   'source-to-durable intervals', integer=True)
                            for phase in statistics.get('phases', {}).values())
            if intervals != (pattern['write_bytes'] + TRANSFER_CHUNK_BYTES - 1) // TRANSFER_CHUNK_BYTES:
                reject('profile', 'source-to-durable intervals omit the exact destination chunks')
    required = plan['cache_crossing_required']
    if type(required) is not bool:
        reject('cache', 'cache-crossing applicability must be a boolean')
    memory = number(plan.get('host_memory_bytes'), 'host memory bytes', integer=True, positive=True)
    source_bytes = sum(pattern['read_bytes'] for pattern in patterns)
    if required != (source_bytes > memory):
        reject('cache', 'cache-crossing applicability differs from the exact source working set')
    if not isinstance(revalidations, list) or len(revalidations) != len(patterns):
        reject('cache', 'retained source revalidation coverage is incomplete')
    for pattern, observed in zip(patterns, revalidations, strict=True):
        if observed.get('pattern') != pattern or observed.get('binding') != binding:
            reject('cache', 'retained read differs from the bound source pattern')
        for field in ('host_write_bytes', 'observed_data_read_bytes', 'process_data_read_bytes',
                      'data_reads_with_process_io', 'data_reads_without_process_io', 'errors'):
            number(observed.get(field), field, integer=True)
        if (observed['host_write_bytes'] or observed['observed_data_read_bytes'] < pattern['read_bytes']
                or observed.get('errors') != 0 or observed.get('readback_ok') is not True):
            reject('cache', 'retained source bytes were not completely verified without writing')
    cache = {'classification': 'WITHIN_HOST_MEMORY_RETAINED_SOURCE_WINDOW', 'source_bytes': source_bytes,
             'host_memory_bytes': memory, 'counter_scope': 'PROCESS_AND_SHARED_DEVICE_NOT_PER_PATH_OR_MEDIA',
             'per_read_attribution': 'NOT_ESTABLISHED'}
    if required:
        if type(plan.get('uncached_read_request_available')) is not bool:
            reject('cache', 'uncached descriptor capability is missing from the bound plan')
        if plan['uncached_read_request_available'] and any(observed.get('uncached_request') is not True
                                                         for observed in revalidations):
            reject('cache', 'a supported uncached descriptor request was omitted')
        minimum = source_bytes - memory
        allocated = sum(number(observed.get('data_allocated_bytes'), 'retained allocated source bytes', integer=True)
                        for observed in observations)
        process_reads = sum(observed['process_data_read_bytes'] for observed in revalidations)
        device_reads = sum(number(observed.get('device_read_bytes'), 'retained device read bytes', integer=True)
                           for observed in revalidations)
        samples = sum(observed['data_reads_with_process_io'] for observed in revalidations)
        if allocated < source_bytes or min(process_reads, device_reads) < minimum or not samples:
            reject('cache', 'retained working set lacks the required cache-crossing and physical I/O observations')
        cache.update(classification='MIXED_CACHE_SOURCE_WINDOW_WITH_PHYSICAL_IO',
                     minimum_bytes_beyond_host_memory=minimum, retained_allocated_source_bytes=allocated,
                     process_accounted_read_bytes=process_reads, shared_device_read_bytes=device_reads,
                     read_samples_with_process_io=samples)
    result['cache'] = cache
    if retained_source:
        source_io = sum(number(x.get('process_source_read_bytes'), 'source process-accounted reads', integer=True)
                        for x in observations)
        device_io = (None if any(x.get('device_read_bytes') is None for x in observations) else
                     sum(number(x['device_read_bytes'], 'source shared-device reads', integer=True) for x in observations))
        minimum = max(0, source_bytes - memory)
        if minimum and (source_io < minimum or device_io is None or device_io < minimum):
            reject('cache', 'retained input lacks its own cache-crossing process and shared-device observations')
        result['retained_source'] = {'source_bytes': source_bytes, 'minimum_bytes_beyond_host_memory': minimum,
            'observed_source_read_bytes': sum(x['observed_source_read_bytes'] for x in observations),
            'observed_source_state_read_bytes': sum(x['observed_source_state_read_bytes'] for x in observations),
            'process_accounted_read_bytes': source_io, 'shared_device_read_bytes': device_io,
            'classification': 'MIXED_CACHE_SOURCE_WINDOW_WITH_PHYSICAL_IO' if minimum else 'WITHIN_HOST_MEMORY',
            'counter_scope': 'PROCESS_AND_SHARED_DEVICE_NOT_PER_PATH_OR_MEDIA', 'per_read_attribution': 'NOT_ESTABLISHED'}
    phase_names = ('FRESH_WRITE_READBACK', 'RESUME_VERIFY', 'RETAINED_REVALIDATION')
    phase_patterns = {name: [] for name in phase_names}
    observed_windows, recovery_history = [], []
    for collection in (observations, revalidations):
        for observed in collection:
            statistics = observed.get('trace_statistics')
            if (not isinstance(statistics, dict) or not isinstance(statistics.get('phases'), dict)
                    or set(statistics['phases']) != set(phase_names) or not isinstance(statistics.get('windows'), list)
                    or not statistics['windows']
                    or not isinstance(observed.get('recovery_history', []), list)):
                reject('statistics', 'source profile lacks recomputed phase and window statistics')
            for window in statistics['windows']:
                if not isinstance(window, dict):
                    reject('statistics', 'source measurement window must be an object')
                number(window.get('active_seconds'), 'active source seconds', positive=True)
                number(window.get('downtime_before_seconds'), 'source downtime seconds')
                observed_windows.append({'artifact': observed['pattern'].get('artifact'), **window})
            recovery_history.extend(observed.get('recovery_history', []))
            captured_calls = 0
            for name, values in statistics['phases'].items():
                if (not isinstance(values, dict) or not isinstance(values.get('calls'), dict)
                        or any(not isinstance(values.get(field), dict) for field in
                               ('durable_chunk_bytes_per_second', 'verified_range_bytes_per_second'))):
                    reject('statistics', 'source phase statistics are malformed')
                for call in values['calls'].values():
                    if not isinstance(call, dict):
                        reject('statistics', 'source call statistics must be objects')
                    captured_calls += number(call.get('samples'), 'captured I/O call count', integer=True)
                phase_patterns[name].append({'artifact': observed['pattern'].get('artifact'), **values})
            if captured_calls <= 0:
                reject('statistics', 'source phase statistics omit all observed I/O calls')
    phase_reports = {}
    for name, entries in phase_patterns.items():
        rates, latencies, count = [], [], 0
        for entry in entries:
            rate = entry[('source_to_durable_chunk_bytes_per_second' if retained_source else 'durable_chunk_bytes_per_second')
                         if name == 'FRESH_WRITE_READBACK' else 'verified_range_bytes_per_second']
            if not isinstance(rate.get('empirical_percentiles'), dict):
                reject('statistics', 'source interval percentiles must be an object')
            samples = number(rate.get('samples'), 'interval sample count', integer=True)
            if samples:
                rates.append(number(rate.get('empirical_percentiles', {}).get('0.05', rate.get('minimum')),
                                    'observed interval throughput lower bound'))
            for call in entry['calls'].values():
                if not isinstance(call, dict):
                    reject('statistics', 'source call statistics must be objects')
                if not isinstance(call.get('empirical_percentiles'), dict):
                    reject('statistics', 'source call percentiles must be an object')
                count += number(call.get('samples'), 'I/O call sample count', integer=True)
                latencies.append(number(call.get('empirical_percentiles', {}).get('0.99', call.get('maximum')),
                                        'observed call latency upper bound'))
        phase_reports[name] = {'patterns': entries, 'io_calls': count,
            'operation_bounds': {'scope': 'CONSERVATIVE_ACROSS_PATTERNS; NOT_GLOBAL_PERCENTILES',
                'throughput_p05_lower_bound_bytes_per_second': min(rates) if rates else None,
                'io_latency_p99_upper_bound_seconds': max(latencies) if latencies else None}}
    result.pop('throughput_bytes_per_second')
    result.pop('latency_seconds')
    result.update(source_phases=phase_reports, measurement_windows=observed_windows,
        active_seconds=sum(window['active_seconds'] for window in observed_windows),
        downtime_seconds=sum(window['downtime_before_seconds'] for window in observed_windows),
        continuous=len(observed_windows) == 1, recovery_history=recovery_history,
        statistic_scope='RECORDED_CALLS_AND_EXECUTOR_TRANSITIONS; NO_ARTIFACT_AVERAGE_PERCENTILES')
    return result


def _journal_path(cartridge: Path, transaction_id: str) -> Path:
    return _transactions_path(cartridge) / f"{transaction_id}.json"


def _candidate_path(cartridge: Path, transaction_id: str) -> Path:
    return _transactions_path(cartridge) / f"{transaction_id}.generation-candidate"


def _restart_material_path(cartridge: Path, digest: str) -> Path:
    return _transactions_path(cartridge) / "material" / _content_hex(digest, digest)


def _generation_path(cartridge: Path, generation: int) -> Path:
    return cartridge / "generations" / f"{generation:020d}.json"


def _training_manifest(resume: dict) -> dict:
    return {field: resume[field] for field in sorted(_TRAINING_MANIFEST_FIELDS)}


def _generation_body(record: dict) -> dict:
    return {
        "generation": record["candidate_generation"],
        "child_id": record["candidate_id"],
        "root_digest": record["candidate_root"],
        "parent_generation": record["expected_parent_generation"],
        "parent_id": record["expected_parent_id"],
        "parent_root": record["expected_parent_root"],
        "training_manifest": _training_manifest(record["resume"]),
        "transaction_id": record["transaction_id"],
    }


def _generation_publication_bytes(
    cartridge: Path,
    transaction_id: str,
    candidate_root_digest: str,
    candidate_root: dict,
    locations: tuple[PageLocation, ...],
    expected_parent_root: str | None,
    context: TransactionContext | None = None,
) -> int:
    """Compute the exact additional Q53 bytes at the generation-publication peak."""

    transaction_id = _transaction_id(transaction_id)
    active = recover_generation(cartridge)
    active_root = active.root_digest if active else None
    if active_root != expected_parent_root:
        _transaction_reject(
            f"transaction:{transaction_id}",
            f"expected parent {expected_parent_root!r}, found {active_root!r}",
            "IDEMPOTENCY_CONFLICT",
        )
    object_id = f"transaction:{transaction_id}"
    resume = _resume_record(
        cartridge,
        candidate_root_digest,
        context,
        object_id,
        persist_material=False,
        locations=locations,
    )
    expected_pages = [
        {"page_digest": row.page_digest, "length": row.length}
        for row in sorted(locations, key=lambda item: item.page_digest)
    ]
    if resume["page_results"] != expected_pages:
        _transaction_reject(object_id, "generation shape locations differ from the candidate index")
    generation = _next_generation(cartridge)
    parent_id = active.child_id if active else None
    candidate_id = _generation_identity(
        candidate_root,
        parent_id,
        _training_manifest(resume),
        [row["page_digest"] for row in resume["page_results"]],
    )
    record = {
        "transaction_id": transaction_id,
        "step": 0,
        "state": _TRANSACTION_STATES[0],
        "candidate_generation": generation,
        "candidate_root": candidate_root_digest,
        "candidate_id": candidate_id,
        "expected_parent_generation": active.generation if active else None,
        "expected_parent_id": parent_id,
        "expected_parent_root": active_root,
        "generation_record_digest": "",
        "dependency_order": list(_DEPENDENCY_ORDER),
        "dependency_cursor": 0,
        "pointer_cursor": 0,
        "resume": resume,
    }
    record["generation_record_digest"] = digest_bytes(
        canonical_bytes(_generation_body(record))
    )
    segment_count = len({row.segment_id for row in locations})
    boundary_count = segment_count + 5
    variants = [record]
    variants.extend(
        {**record, "step": step, "state": _TRANSACTION_STATES[step]}
        for step in range(1, 5)
    )
    variants.extend(
        {
            **record,
            "step": 5,
            "state": _TRANSACTION_STATES[5],
            "dependency_cursor": cursor,
        }
        for cursor in range(boundary_count + 2)
    )
    variants.append({
        **record,
        "step": 6,
        "state": _TRANSACTION_STATES[6],
        "dependency_cursor": boundary_count + 1,
    })
    variants.extend(
        {
            **record,
            "step": 7,
            "state": _TRANSACTION_STATES[7],
            "dependency_cursor": boundary_count + 1,
            "pointer_cursor": pointer,
        }
        for pointer in (1, 2, 3)
    )
    variants.append({
        **record,
        "step": 8,
        "state": _TRANSACTION_STATES[8],
        "dependency_cursor": boundary_count + 1,
        "pointer_cursor": 3,
    })
    journal_sizes = []
    for variant in variants:
        _validate_transaction(
            variant, f"transaction:{transaction_id}"
        )
        journal_sizes.append(len(_envelope(variant)[1]))
    journal_peak = max(
        journal_sizes[0],
        *(left + right for left, right in zip(journal_sizes, journal_sizes[1:])),
    )
    generation_bytes = len(_envelope(_generation_body(record))[1])
    material_bytes = 0
    material_digests = set()
    for payload, digest in (
        (context.statistics if context is not None else None, resume["statistics_digest"]),
        (context.rng_state if context is not None else None, resume["rng_state_digest"]),
    ):
        if payload is None or digest in material_digests:
            continue
        material_digests.add(digest)
        path = _restart_material_path(cartridge, digest)
        if path.exists():
            try:
                observed = path.read_bytes()
            except OSError as error:
                _transaction_reject(object_id, f"restart material is unavailable: {error}")
            if digest_bytes(observed) != digest:
                _transaction_reject(object_id, "restart material does not match its identity")
        else:
            material_bytes = _capacity_sum((material_bytes, len(payload)), transaction_id)
    return _capacity_sum((material_bytes, journal_peak, generation_bytes), transaction_id)


def generation_publication_shape(
    cartridge: str | Path,
    transaction_id: str,
    candidate_root: str,
    *,
    expected_parent_root: str | None,
    context: TransactionContext | None = None,
) -> dict[str, int]:
    """Return exact bytes for the next parent-to-callable generation transition."""

    path = Path(cartridge)
    root = load_root(path, candidate_root)
    locations = tuple(_read_index(path, candidate_root).values())
    return {
        "publication_bytes": _generation_publication_bytes(
            path,
            transaction_id,
            candidate_root,
            root,
            locations,
            expected_parent_root,
            context,
        )
    }


def _validate_generation(record: object, object_id: str) -> dict:
    if not isinstance(record, dict) or set(record) != _GENERATION_FIELDS:
        _transaction_reject(object_id, "generation record has an incorrect field set")
    generation = record["generation"]
    parent_generation = record["parent_generation"]
    parent_id = record["parent_id"]
    parent_root = record["parent_root"]
    if type(generation) is not int or not 1 <= generation <= _MAX_JSON_INTEGER:
        _transaction_reject(object_id, "generation must be a positive RFC 8785-safe integer")
    if (len({parent_generation is None, parent_id is None, parent_root is None}) != 1
            or (parent_generation is not None
                and (type(parent_generation) is not int or not 1 <= parent_generation < generation))):
        _transaction_reject(
            object_id, "parent generation, identity, and root must form one earlier generation"
        )
    _transaction_digest(record["child_id"], object_id)
    _transaction_digest(record["root_digest"], object_id)
    if parent_root is not None:
        _transaction_digest(parent_id, object_id)
        _transaction_digest(parent_root, object_id)
    _validate_training_manifest(record["training_manifest"], object_id, "ROOT_INVALID")
    _transaction_id(record["transaction_id"])
    return record


def _counter(field: str, value: object, object_id: str) -> int | None:
    if value is not None and (type(value) is not int or not 0 <= value <= _MAX_JSON_INTEGER):
        _transaction_reject(object_id, f"resume {field} must be null or a nonnegative safe integer")
    return value


def _validate_training_manifest(manifest: object, object_id: str, error_code: str) -> dict:
    def reject(detail: str) -> None:
        _transaction_reject(object_id, detail, error_code)

    if not isinstance(manifest, dict) or set(manifest) != _TRAINING_MANIFEST_FIELDS:
        reject("training manifest has an incorrect field set")
    version = manifest["operation_version"]
    if not isinstance(version, str) or not version or version != version.strip():
        reject("resume operation_version must be exact nonempty text")
    inputs = manifest["input_digests"]
    if not isinstance(inputs, list) or not inputs or len(inputs) != len(set(inputs)):
        reject("resume input_digests must be a nonempty unique list")
    for digest in inputs:
        try:
            _transaction_digest(digest, object_id)
        except CassetteError:
            reject("resume input_digests contain a malformed digest")
    for field in ("random_seed", "optimizer_step", "data_cursor"):
        try:
            _counter(field, manifest[field], object_id)
        except CassetteError:
            reject(f"resume {field} is malformed")
    for field in ("statistics_digest", "rng_state_digest"):
        if manifest[field] is not None:
            try:
                _transaction_digest(manifest[field], object_id)
            except CassetteError:
                reject(f"resume {field} is malformed")
    loss_scale = manifest["loss_scale"]
    if loss_scale is not None and (not isinstance(loss_scale, str) or not loss_scale):
        reject("resume loss_scale must be null or exact numeric text")
    return manifest


def _validate_resume(resume: object, object_id: str, error_code: str) -> dict:
    def reject(detail: str) -> None:
        _transaction_reject(object_id, detail, error_code)

    if not isinstance(resume, dict) or set(resume) != _RESUME_FIELDS:
        reject("journal resume material has an incorrect field set")
    _validate_training_manifest(_training_manifest(resume), object_id, error_code)
    pages = resume["page_results"]
    if (not isinstance(pages, list) or not pages
            or any(not isinstance(page, dict) or set(page) != {"page_digest", "length"}
                   or type(page["length"]) is not int or not 0 < page["length"] <= PAGE_BYTES
                   for page in pages)
            or pages != sorted(pages, key=lambda page: page["page_digest"])
            or len({page["page_digest"] for page in pages}) != len(pages)):
        reject("resume page_results must be one sorted record per candidate page")
    for page in pages:
        try:
            _transaction_digest(page["page_digest"], object_id)
        except CassetteError:
            reject("resume page_results contain a malformed digest")
    return resume


def _restart_material_digest(payload: object, field: str, object_id: str) -> str | None:
    if payload is None:
        return None
    if not isinstance(payload, bytes):
        _transaction_reject(object_id, f"TransactionContext {field} must be bytes", "INVALID_REQUEST")
    return digest_bytes(payload)


def _write_restart_material(
    cartridge: Path,
    payload: bytes,
    digest: str,
    object_id: str,
    *,
    capacity_controller: CapacityTransitionController | None = None,
    operation_id: str | None = None,
    boundary_id: str | None = None,
) -> None:
    path = _restart_material_path(cartridge, digest)
    if path.exists():
        try:
            observed = path.read_bytes()
        except OSError as error:
            _transaction_reject(object_id, f"restart material is unavailable: {error}", "SOURCE_UNAVAILABLE")
        if digest_bytes(observed) != digest:
            _transaction_reject(object_id, "restart material does not match its identity", "SOURCE_UNAVAILABLE")
        return
    operation_id = operation_id or f"restart-{_content_hex(digest, digest)}"
    capacity_controller = _capacity_coordinator(
        cartridge, capacity_controller, operation_id
    )
    _claimed_durable_replace(
        capacity_controller,
        operation_id,
        boundary_id or f"{object_id}:restart:{digest}",
        path,
        payload,
        object_id,
        "payload_bytes",
    )


def _read_restart_material(
    cartridge: Path, digest: str | None, field: str, object_id: str
) -> bytes | None:
    if digest is None:
        return None
    path = _restart_material_path(cartridge, digest)
    try:
        payload = path.read_bytes()
    except OSError as error:
        _transaction_reject(object_id, f"resume {field} bytes are unavailable: {error}", "SOURCE_UNAVAILABLE")
    if digest_bytes(payload) != digest:
        _transaction_reject(object_id, f"resume {field} bytes do not match their digest", "SOURCE_UNAVAILABLE")
    return payload


def _resume_record(
    cartridge: Path,
    candidate_root: str,
    context: TransactionContext | None,
    object_id: str,
    *,
    persist_material: bool,
    locations: tuple[PageLocation, ...] | None = None,
    capacity_controller: CapacityTransitionController | None = None,
    operation_id: str | None = None,
) -> dict:
    if context is not None and not isinstance(context, TransactionContext):
        _transaction_reject(object_id, "TransactionContext required", "INVALID_REQUEST")
    context = context or TransactionContext("store-generation-v1", (candidate_root,))
    if not isinstance(context.input_digests, tuple):
        _transaction_reject(object_id, "TransactionContext input_digests must be a tuple", "INVALID_REQUEST")
    statistics_digest = _restart_material_digest(context.statistics, "statistics", object_id)
    rng_state_digest = _restart_material_digest(context.rng_state, "rng_state", object_id)
    if persist_material:
        if statistics_digest is not None:
            _write_restart_material(
                cartridge,
                context.statistics,
                statistics_digest,
                object_id,
                capacity_controller=capacity_controller,
                operation_id=operation_id,
                boundary_id=f"{object_id}:restart:statistics",
            )
        if rng_state_digest is not None:
            _write_restart_material(
                cartridge,
                context.rng_state,
                rng_state_digest,
                object_id,
                capacity_controller=capacity_controller,
                operation_id=operation_id,
                boundary_id=f"{object_id}:restart:rng-state",
            )
    candidate_locations = (
        tuple(_read_index(cartridge, candidate_root).values())
        if locations is None else locations
    )
    resume = {
        "operation_version": context.operation_version,
        "input_digests": list(context.input_digests),
        "random_seed": context.random_seed,
        "statistics_digest": statistics_digest,
        "page_results": [
            {"page_digest": location.page_digest, "length": location.length}
            for location in sorted(
                candidate_locations, key=lambda item: item.page_digest
            )
        ],
        "optimizer_step": context.optimizer_step,
        "rng_state_digest": rng_state_digest,
        "data_cursor": context.data_cursor,
        "loss_scale": context.loss_scale,
    }
    return _validate_resume(resume, object_id, "INVALID_REQUEST")


def _validate_transaction(record: object, object_id: str) -> dict:
    if not isinstance(record, dict) or set(record) != _TRANSACTION_FIELDS:
        _transaction_reject(object_id, "journal record has an incorrect field set", "SOURCE_UNAVAILABLE")
    step = record["step"]
    if (type(step) is not int or not 0 <= step < len(_TRANSACTION_STATES)
            or record["state"] != _TRANSACTION_STATES[step]):
        _transaction_reject(object_id, "journal step and Q25 state disagree", "SOURCE_UNAVAILABLE")
    dependency_cursor = record["dependency_cursor"]
    pointer_cursor = record["pointer_cursor"]
    if (type(dependency_cursor) is not int
            or not 0 <= dependency_cursor <= _MAX_JSON_INTEGER
            or (step < 5 and dependency_cursor != 0)):
        _transaction_reject(object_id, "journal dependency cursor is invalid", "SOURCE_UNAVAILABLE")
    if (type(pointer_cursor) is not int or pointer_cursor < 0
            or (step < 7 and pointer_cursor != 0)
            or (step == 7 and pointer_cursor not in {1, 2, 3})
            or (step == 8 and pointer_cursor != 3)):
        _transaction_reject(object_id, "journal pointer cursor is invalid", "SOURCE_UNAVAILABLE")
    _transaction_id(record["transaction_id"])
    if record["dependency_order"] != list(_DEPENDENCY_ORDER):
        _transaction_reject(object_id, "journal dependency order is not Q73's order", "SOURCE_UNAVAILABLE")
    _validate_resume(record["resume"], object_id, "SOURCE_UNAVAILABLE")
    generation = _validate_generation(_generation_body(record), object_id)
    expected_digest = digest_bytes(canonical_bytes(generation))
    if record["generation_record_digest"] != expected_digest:
        _transaction_reject(object_id, "journal does not bind its candidate generation", "SOURCE_UNAVAILABLE")
    return record


def _load_transaction(cartridge: Path, transaction_id: str) -> dict:
    object_id = f"transaction:{_transaction_id(transaction_id)}"
    record = _validate_transaction(
        _read_envelope(_journal_path(cartridge, transaction_id), object_id, "SOURCE_UNAVAILABLE"),
        object_id,
    )
    _read_restart_material(
        cartridge, record["resume"]["statistics_digest"], "statistics", object_id
    )
    _read_restart_material(
        cartridge, record["resume"]["rng_state_digest"], "rng_state", object_id
    )
    return record


def _write_transaction(
    cartridge: Path,
    record: dict,
    *,
    capacity_controller: CapacityTransitionController | None = None,
    operation_id: str | None = None,
    boundary_id: str | None = None,
) -> None:
    transaction_id = record["transaction_id"]
    object_id = f"transaction:{transaction_id}"
    _validate_transaction(record, object_id)
    _read_restart_material(
        cartridge, record["resume"]["statistics_digest"], "statistics", object_id
    )
    _read_restart_material(
        cartridge, record["resume"]["rng_state_digest"], "rng_state", object_id
    )
    _, payload = _envelope(record)
    operation_id = operation_id or f"generation-{transaction_id}"
    capacity_controller = _capacity_coordinator(
        cartridge, capacity_controller, operation_id
    )
    _claimed_durable_replace(
        capacity_controller,
        operation_id,
        boundary_id or f"{object_id}:journal:{record['step']}",
        _journal_path(cartridge, transaction_id),
        payload,
        object_id,
        "journal_bytes",
    )


def _public_transaction(record: dict) -> TransactionState:
    return TransactionState(
        record["transaction_id"], record["state"], record["step"],
        record["candidate_generation"], record["candidate_root"],
        record["dependency_cursor"], record["pointer_cursor"],
    )


def _load_generation(path: Path) -> dict:
    match = _GENERATION_NAME.fullmatch(path.name)
    object_id = f"generation:{path.name}"
    if match is None:
        _transaction_reject(object_id, "generation filename is not a fixed-width integer")
    record = _validate_generation(_read_envelope(path, object_id, "ROOT_INVALID"), object_id)
    if record["generation"] != int(match.group(1)):
        _transaction_reject(object_id, "generation filename and record disagree")
    return record


def _generation_files(cartridge: Path) -> tuple[Path, ...]:
    directory = cartridge / "generations"
    if not directory.exists():
        return ()
    files = []
    for path in directory.iterdir():
        if path.name.startswith("."):
            continue
        if not path.is_file() or _GENERATION_NAME.fullmatch(path.name) is None:
            _transaction_reject(f"generation:{path.name}", "generation directory contains an unknown object")
        files.append(path)
    return tuple(sorted(files, reverse=True))


_VERIFIED_SEGMENTS: dict[str, tuple] = {}


def _dependency_state(path: Path) -> tuple | None:
    """Identify one file's exact on-disk state; any write, replacement or metadata change alters it."""
    try:
        item = path.stat()
    except OSError:
        return None
    return (item.st_dev, item.st_ino, item.st_size, item.st_mtime_ns, item.st_ctime_ns)


def _segment_pass(path: Path, pending: list[PageLocation], proved: set, page_sink, root_digest: str) -> str:
    """Q60: hash one segment and prove its pages from the same bytes, so each byte leaves the drive once.

    Q42: when tracing, each drive request is one "segment_read" event, written after its pages are
    proved; "pages" lists only the pages this request's bytes completed and proved, so a page is
    attributed to exactly one request and a page that fails here is traced by its per-page reread.
    """
    digest, window, start, cursor, request = blake3(), bytearray(), 0, 0, 0
    traced = bool(os.environ.get("CASSETTE_PAGE_TRACE"))
    with path.open("rb") as handle:
        # One request spans many pages: a spinning drive pays a fixed delay per request, whatever its length.
        while payload := handle.read(8 * PAGE_BYTES):
            digest.update(payload)
            window += payload
            completed = []
            while cursor < len(pending) and pending[cursor].offset + pending[cursor].length <= start + len(window):
                location, cursor = pending[cursor], cursor + 1
                if location.offset < start:
                    continue
                page = bytes(window[location.offset - start:location.offset - start + location.length])
                # A page that disagrees here is left to the per-page read below, which names the defect.
                if digest_bytes(page) == location.page_digest:
                    proved.add((location.page_digest, location.offset, location.length))
                    if traced:
                        completed.append(location.page_digest)
                    if page_sink is not None:
                        page_sink(location.page_digest, page)
            if traced:
                _page_trace(root_digest, {"kind": "segment_read", "root_digest": root_digest, "pages": completed,
                                          "page_read": {"segment_id": f"blake3:{path.name}",
                                                        "segment_offset": request, "length": len(payload)}})
            request += len(payload)
            keep = pending[cursor].offset if cursor < len(pending) else start + len(window)
            drop = max(0, min(keep - start, len(window)))
            del window[:drop]
            start += drop
    return f"blake3:{digest.hexdigest()}"


def _verify_dependency_paths(cartridge: Path, root_digest: str, page_sink=None) -> tuple[dict, tuple[Path, ...]]:
    # Q60: a segment's bytes and each page location are hashed at least once in this process and again whenever
    # the segment file's on-disk state differs. One commit otherwise re-hashed the whole model at every step.
    # page_sink receives each page as it is proved, so a consumer need not read the same bytes again.
    root = load_root(cartridge, root_digest)
    locations = _read_index(cartridge, root_digest)
    by_segment: dict[str, list[PageLocation]] = {}
    for location in locations.values():
        by_segment.setdefault(location.segment_id, []).append(location)
    segment_ids = sorted(by_segment)
    segment_paths = tuple(
        cartridge / "segments" / _content_hex(segment_id, segment_id)
        for segment_id in segment_ids
    )
    verified = {}
    for segment_id, path in zip(segment_ids, segment_paths, strict=True):
        before = _dependency_state(path)
        known = _VERIFIED_SEGMENTS.get(str(path))
        if known is not None and before is not None and known[0] == before:
            verified[segment_id] = known[1]
            continue
        proved: set = set()
        try:
            observed = _segment_pass(path, sorted(by_segment[segment_id], key=lambda item: item.offset), proved, page_sink,
                                     root_digest)
        except OSError as error:
            _q57_reject(segment_id, f"segment is unavailable: {error}", "PAGE_CORRUPT")
        if observed != segment_id:
            _q57_reject(segment_id, "segment bytes do not match their identity", "PAGE_CORRUPT")
        if before is not None and _dependency_state(path) == before:
            _VERIFIED_SEGMENTS[str(path)] = (before, proved)
            verified[segment_id] = proved
    for location in sorted(locations.values(), key=lambda item: item.page_digest):
        pages = verified.get(location.segment_id)
        key = (location.page_digest, location.offset, location.length)
        if pages is not None and key in pages:
            continue
        payload = _read_page(cartridge, location, root_digest)
        if page_sink is not None:
            page_sink(location.page_digest, payload)
        if pages is not None:
            pages.add(key)
    return root, (*segment_paths, _index_path(cartridge, root_digest),
                  cartridge / "roots" / _content_hex(root_digest, root_digest))


def verify_root_content(cartridge: str | Path, root_digest: str) -> dict:
    """Verify every candidate segment, page, index, and root before generation publication."""

    return _verify_dependency_paths(Path(cartridge), root_digest)[0]


def _semantic_manifest(root: dict) -> dict:
    return {
        "root_identity": root["identity"],
        "parents": root["parents"],
        "semantic_assets": root["semantic_assets"],
        "tensor_maps": root["tensor_maps"],
        "operators": root["operators"],
        "deltas": root["deltas"],
    }


def _generation_identity(
    root: dict,
    parent_id: str | None,
    training_manifest: dict,
    ordered_page_digests: list[str],
) -> str:
    return digest_bytes(canonical_bytes({
        "parent_id": parent_id,
        "training_manifest": training_manifest,
        "ordered_page_or_delta_digests": ordered_page_digests,
        "semantic_manifest": _semantic_manifest(root),
    }))


def _verify_generation_binding(cartridge: Path, record: dict, root: dict) -> None:
    object_id = f"generation:{record['generation']}"
    if record["parent_generation"] is not None:
        parent = _load_generation(_generation_path(cartridge, record["parent_generation"]))
        if (parent["child_id"] != record["parent_id"]
                or parent["root_digest"] != record["parent_root"]):
            _transaction_reject(object_id, "generation parent binding is inconsistent")
    pages = sorted(_read_index(cartridge, record["root_digest"]), key=str)
    expected = _generation_identity(
        root, record["parent_id"], record["training_manifest"], pages
    )
    if expected != record["child_id"]:
        _transaction_reject(object_id, "child identity does not match the Q73 preimage")


def _valid_generations(cartridge: Path, verify_dependencies: bool, *, highest_only: bool = False,
                       page_sink=None) -> tuple[GenerationPin, ...]:
    pins = []
    failures = []
    for path in _generation_files(cartridge):
        try:
            record = _load_generation(path)
            root = (_verify_dependency_paths(cartridge, record["root_digest"], page_sink)[0]
                    if verify_dependencies else load_root(cartridge, record["root_digest"]))
            _verify_generation_binding(cartridge, record, root)
            pins.append(GenerationPin(record["generation"], record["child_id"], record["root_digest"]))
            if highest_only:
                break
        except CassetteError as error:
            failures.append(error)
    if not pins and failures:
        raise failures[0]
    return tuple(pins)


def pin_generation(cartridge: str | Path) -> GenerationPin | None:
    """Pin the highest callable generation without allowing a later commit to change this reader."""

    generations = _valid_generations(Path(cartridge), False, highest_only=True)
    return generations[0] if generations else None


def recover_generation(cartridge: str | Path, *, page_sink=None) -> GenerationPin | None:
    """Rehash every dependency and select the highest valid generation after mount or process death.

    page_sink(page_digest, payload) observes each page as it is proved; it may see pages of a generation
    that is then rejected, so a consumer keeps them only when the returned pin names the root it expected.
    """

    generations = _valid_generations(Path(cartridge), True, highest_only=True, page_sink=page_sink)
    return generations[0] if generations else None


def _capacity_boundary_marker(cartridge: Path) -> tuple[GenerationPin | None, bool]:
    """Capture the latest exact generation pointer and whether its full revision is callable."""

    paths = _generation_files(cartridge)
    if not paths:
        return None, True
    record = _load_generation(paths[0])
    marker = GenerationPin(record["generation"], record["child_id"], record["root_digest"])
    try:
        callable_generation = recover_generation(cartridge)
    except CassetteError:
        callable_generation = None
    return marker, callable_generation == marker


def _recover_capacity_boundary(cartridge: Path, claim: CapacityClaim) -> bool:
    """Prove this failed transition retained its parent or published its own exact child."""

    try:
        observed, callable_observed = _capacity_boundary_marker(cartridge)
    except CassetteError:
        return False
    parent = claim.recovery_parent
    if observed == parent:
        return not claim.recovery_parent_callable or callable_observed
    if observed is None:
        return False
    if parent is None:
        expected_generation = 0
        expected_parent = (None, None, None)
    else:
        expected_generation = parent.generation + 1
        expected_parent = (parent.generation, parent.child_id, parent.root_digest)
    if observed.generation != expected_generation or not callable_observed:
        return False
    try:
        record = _load_generation(_generation_path(cartridge, observed.generation))
    except CassetteError:
        return False
    return (
        record["transaction_id"] == claim.transition.operation_id
        and (
            record["parent_generation"],
            record["parent_id"],
            record["parent_root"],
        ) == expected_parent
    )


def _cartridge_identity_path(cartridge: Path) -> Path:
    return cartridge / _CARTRIDGE_IDENTITY_NAME


def _read_cartridge_uuid(cartridge: Path) -> str:
    path = _cartridge_identity_path(cartridge)
    try:
        payload = path.read_bytes()
        record = json.loads(payload, object_pairs_hook=_unique_object)
        if (not isinstance(record, dict) or set(record) != {"cartridge_uuid"}
                or canonical_bytes(record) != payload):
            raise ValueError("identity marker is not exact canonical content")
        return _normalize_uuid(record["cartridge_uuid"], "cartridge_uuid")
    except FileNotFoundError as error:
        if not cartridge.is_dir():
            raise
        _lifecycle_reject(
            "unidentified", f"cartridge identity marker is absent: {error}",
            "CARTRIDGE_IDENTITY_MISMATCH",
        )
    except CassetteError as error:
        _lifecycle_reject(
            "unidentified", f"cartridge identity marker is invalid: {error.detail}",
            "CARTRIDGE_IDENTITY_MISMATCH",
        )
    except (UnicodeDecodeError, json.JSONDecodeError, ValueError) as error:
        _lifecycle_reject(
            "unidentified", f"cartridge identity marker is unavailable or invalid: {error}",
            "CARTRIDGE_IDENTITY_MISMATCH",
        )


def initialize_cartridge(
    cartridge: str | Path,
    cartridge_uuid: str | None = None,
    *,
    capacity_controller: CapacityCoordinator | None = None,
    operation_id: str = "initialize-cartridge",
) -> str:
    """Create one immutable logical cartridge UUID with durable readback on a writable volume."""

    cartridge = Path(cartridge)
    path = _cartridge_identity_path(cartridge)
    if path.exists():
        observed = _read_cartridge_uuid(cartridge)
        if cartridge_uuid is not None and observed != _normalize_uuid(
            cartridge_uuid, "cartridge_uuid"
        ):
            _lifecycle_reject(
                observed, "the immutable cartridge UUID cannot be replaced",
                "CARTRIDGE_IDENTITY_MISMATCH",
            )
        return observed
    if not cartridge.is_dir():
        _lifecycle_reject(
            "unidentified", "cartridge directory is unavailable", "CARTRIDGE_DISCONNECTED"
        )
    if os.statvfs(cartridge).f_flag & os.ST_RDONLY:
        _lifecycle_reject(
            "unidentified", "cannot initialize a cartridge on a read-only volume",
            "CARTRIDGE_READ_ONLY",
        )
    logical_uuid = (
        str(uuid.uuid4()) if cartridge_uuid is None
        else _normalize_uuid(cartridge_uuid, "cartridge_uuid")
    )
    payload = canonical_bytes({"cartridge_uuid": logical_uuid})
    capacity_controller = _capacity_coordinator(
        cartridge, capacity_controller, operation_id
    )
    _claimed_durable_replace(
        capacity_controller,
        operation_id,
        "cartridge:identity",
        path,
        payload,
        f"cartridge:{logical_uuid}",
        "payload_bytes",
    )
    if _read_cartridge_uuid(cartridge) != logical_uuid:
        _lifecycle_reject(
            logical_uuid, "cartridge UUID changed during durable readback",
            "CARTRIDGE_IDENTITY_MISMATCH",
        )
    return logical_uuid


def create_selected_root(
    selection: DriveSelection,
    destination_path: str,
    *,
    operation_id: str,
    cartridge_uuid: str | None = None,
) -> tuple[Path, str]:
    """Create or reopen one relative Cassette root below an existing selected-volume directory."""

    if (
        not isinstance(destination_path, str)
        or not destination_path
        or destination_path.startswith("/")
        or any(_DRIVE_ROOT_NAME.fullmatch(part) is None for part in destination_path.split("/"))
        or not isinstance(operation_id, str)
        or not operation_id
    ):
        _drive_reject("unidentified", "relative destination path or operation ID is invalid", "INVALID_REQUEST")
    selection = revalidate_external_apfs_volume(selection)
    if selection.volume.read_only:
        _drive_reject(
            selection.volume.volume_uuid,
            "selected APFS volume is read-only",
            "CARTRIDGE_READ_ONLY",
        )
    volume_root = Path(selection.volume.mount_path)
    volume_device = volume_root.stat().st_dev
    cartridge = volume_root.joinpath(*destination_path.split("/"))
    parent = volume_root
    for segment in destination_path.split("/")[:-1]:
        parent = parent / segment
        try:
            metadata = parent.lstat()
        except OSError as error:
            _drive_reject(
                selection.volume.volume_uuid,
                f"relative destination parent {segment!r} is unavailable: {error}",
                "CONTAINMENT_REJECTED",
            )
        if (
            stat.S_ISLNK(metadata.st_mode)
            or not stat.S_ISDIR(metadata.st_mode)
            or metadata.st_dev != volume_device
        ):
            _drive_reject(
                selection.volume.volume_uuid,
                f"relative destination parent {segment!r} is not an ordinary directory on the selected volume",
                "CONTAINMENT_REJECTED",
            )
    marker = _cartridge_identity_path(cartridge)
    try:
        cartridge_metadata = cartridge.lstat()
    except FileNotFoundError:
        cartridge_exists = False
    except OSError as error:
        _drive_reject(
            selection.volume.volume_uuid,
            f"relative destination path is unavailable: {error}",
            "CONTAINMENT_REJECTED",
        )
    else:
        cartridge_exists = True
        if (
            stat.S_ISLNK(cartridge_metadata.st_mode)
            or not stat.S_ISDIR(cartridge_metadata.st_mode)
            or cartridge_metadata.st_dev != volume_device
        ):
            _drive_reject(
                selection.volume.volume_uuid,
                "selected root is not an ordinary directory on the selected volume",
                "CONTAINMENT_REJECTED",
            )
    if cartridge_exists and not marker.exists():
        _drive_reject(
            selection.volume.volume_uuid,
            "selected root already exists without a Cassette identity marker",
            "CONTAINMENT_REJECTED",
        )
    coordinator = CapacityCoordinator(cartridge)
    if not cartridge_exists:
        try:
            _claimed_directories(
                coordinator,
                operation_id,
                "drive:selected-root",
                cartridge,
                f"volume:{selection.volume.volume_uuid}",
            )
        except OSError as error:
            _drive_reject(
                selection.volume.volume_uuid,
                f"actual writer mkdir failed with {error.__class__.__name__} errno {error.errno}; no cause is inferred",
            )
    try:
        cartridge_id = initialize_cartridge(
            cartridge,
            cartridge_uuid,
            capacity_controller=coordinator,
            operation_id=operation_id,
        )
    except OSError as error:
        _drive_reject(
            selection.volume.volume_uuid,
            f"actual writer initialization failed with {error.__class__.__name__} errno {error.errno}; no cause is inferred",
        )
    revalidate_external_apfs_volume(selection)
    return cartridge, cartridge_id


def _cartridge_snapshot(
    cartridge: Path, cartridge_uuid: str, filesystem_uuid: str
) -> tuple[CartridgeIdentity, bool]:
    if _read_cartridge_uuid(cartridge) != cartridge_uuid:
        _lifecycle_reject(
            cartridge_uuid, "mounted volume contains another logical cartridge",
            "CARTRIDGE_IDENTITY_MISMATCH",
        )
    pin = recover_generation(cartridge)
    read_only = bool(os.statvfs(cartridge).f_flag & os.ST_RDONLY)
    return (
        CartridgeIdentity(
            cartridge_uuid,
            filesystem_uuid,
            pin.generation if pin is not None else None,
            pin.root_digest if pin is not None else None,
        ),
        read_only,
    )


def _next_generation(cartridge: Path) -> int:
    files = _generation_files(cartridge)
    return int(files[0].stem) + 1 if files else 1


def begin_generation(
    cartridge: str | Path,
    transaction_id: str,
    candidate_root: str,
    *,
    expected_parent_root: str | None,
    context: TransactionContext | None = None,
    capacity_controller: CapacityTransitionController | None = None,
    operation_id: str | None = None,
) -> TransactionState:
    """Durably prepare one idempotent Q25/Q60 transaction against an exact parent generation."""

    cartridge = Path(cartridge)
    transaction_id = _transaction_id(transaction_id)
    object_id = f"transaction:{transaction_id}"
    operation_id = operation_id or f"generation-{transaction_id}"
    capacity_controller = _capacity_coordinator(
        cartridge, capacity_controller, operation_id
    )
    candidate_root = _transaction_digest(candidate_root, object_id)
    candidate = load_root(cartridge, candidate_root)
    journal = _journal_path(cartridge, transaction_id)
    if journal.exists():
        record = _load_transaction(cartridge, transaction_id)
        requested_resume = (
            _resume_record(
                cartridge, candidate_root, context, object_id, persist_material=False
            )
            if context is not None else None
        )
        if (record["candidate_root"] != candidate_root
                or record["expected_parent_root"] != expected_parent_root
                or (requested_resume is not None and record["resume"] != requested_resume)):
            _transaction_reject(
                object_id,
                "idempotency key names different candidate, parent, or restart material",
                "IDEMPOTENCY_CONFLICT",
            )
        return _public_transaction(record)

    active = recover_generation(cartridge)
    active_root = active.root_digest if active else None
    if expected_parent_root != active_root:
        _transaction_reject(
            f"transaction:{transaction_id}",
            f"expected parent {expected_parent_root!r}, found {active_root!r}",
            "IDEMPOTENCY_CONFLICT",
        )
    resume = _resume_record(
        cartridge,
        candidate_root,
        context,
        object_id,
        persist_material=True,
        capacity_controller=capacity_controller,
        operation_id=operation_id,
    )
    generation = _next_generation(cartridge)
    parent_id = active.child_id if active else None
    candidate_id = _generation_identity(
        candidate,
        parent_id,
        _training_manifest(resume),
        [page["page_digest"] for page in resume["page_results"]],
    )
    record = {
        "transaction_id": transaction_id,
        "step": 0,
        "state": _TRANSACTION_STATES[0],
        "candidate_generation": generation,
        "candidate_root": candidate_root,
        "candidate_id": candidate_id,
        "expected_parent_generation": active.generation if active else None,
        "expected_parent_id": parent_id,
        "expected_parent_root": active_root,
        "generation_record_digest": "",
        "dependency_order": list(_DEPENDENCY_ORDER),
        "dependency_cursor": 0,
        "pointer_cursor": 0,
        "resume": resume,
    }
    record["generation_record_digest"] = digest_bytes(canonical_bytes(_generation_body(record)))
    _write_transaction(
        cartridge,
        record,
        capacity_controller=capacity_controller,
        operation_id=operation_id,
        boundary_id=f"{object_id}:journal:begin",
    )
    return _public_transaction(record)


def transaction_state(cartridge: str | Path, transaction_id: str) -> TransactionState:
    """Read one journal only after its canonical bytes and bound candidate verify."""

    return _public_transaction(_load_transaction(Path(cartridge), transaction_id))


def load_transaction_context(
    cartridge: str | Path, transaction_id: str
) -> TransactionContext:
    """Reconstruct exact Q25/Q60 restart state only from verified cartridge objects."""

    cartridge = Path(cartridge)
    record = _load_transaction(cartridge, transaction_id)
    resume = record["resume"]
    object_id = f"transaction:{record['transaction_id']}"
    return TransactionContext(
        resume["operation_version"],
        tuple(resume["input_digests"]),
        random_seed=resume["random_seed"],
        statistics=_read_restart_material(
            cartridge, resume["statistics_digest"], "statistics", object_id
        ),
        optimizer_step=resume["optimizer_step"],
        rng_state=_read_restart_material(
            cartridge, resume["rng_state_digest"], "rng_state", object_id
        ),
        data_cursor=resume["data_cursor"],
        loss_scale=resume["loss_scale"],
    )


def _candidate_payload(record: dict) -> bytes:
    record_digest, payload = _envelope(_generation_body(record))
    if record_digest != record["generation_record_digest"]:
        _transaction_reject(f"transaction:{record['transaction_id']}", "candidate digest changed")
    return payload


def _write_candidate(
    cartridge: Path,
    record: dict,
    *,
    capacity_controller: CapacityTransitionController | None = None,
    operation_id: str | None = None,
    boundary_id: str | None = None,
) -> Path:
    path = _candidate_path(cartridge, record["transaction_id"])
    payload = _candidate_payload(record)
    operation_id = operation_id or f"generation-{record['transaction_id']}"
    capacity_controller = _capacity_coordinator(
        cartridge, capacity_controller, operation_id
    )

    _claimed_durable_replace(
        capacity_controller,
        operation_id,
        boundary_id or f"transaction:{record['transaction_id']}:candidate",
        path,
        payload,
        f"transaction:{record['transaction_id']}",
        "payload_bytes",
    )
    return path


def _ensure_candidate(
    cartridge: Path,
    record: dict,
    *,
    capacity_controller: CapacityTransitionController | None = None,
    operation_id: str | None = None,
) -> Path:
    path = _candidate_path(cartridge, record["transaction_id"])
    expected = _candidate_payload(record)
    try:
        observed = path.read_bytes()
    except OSError:
        observed = None
    if observed != expected:
        path = _write_candidate(
            cartridge,
            record,
            capacity_controller=capacity_controller,
            operation_id=operation_id,
            boundary_id=f"transaction:{record['transaction_id']}:candidate-repair",
        )
        try:
            observed = path.read_bytes()
        except OSError as error:
            _transaction_reject(f"transaction:{record['transaction_id']}", f"candidate readback failed: {error}")
    if observed != expected:
        _transaction_reject(f"transaction:{record['transaction_id']}", "candidate readback digest changed")
    return path


def _publish_candidate(
    cartridge: Path,
    record: dict,
    repair: bool = False,
    *,
    capacity_controller: CapacityTransitionController | None = None,
    operation_id: str | None = None,
) -> Path:
    operation_id = operation_id or f"generation-{record['transaction_id']}"
    capacity_controller = _capacity_coordinator(
        cartridge, capacity_controller, operation_id
    )
    destination = _generation_path(cartridge, record["candidate_generation"])
    expected = _candidate_payload(record)
    if destination.exists():
        if destination.read_bytes() != expected:
            _transaction_reject(f"generation:{record['candidate_generation']}", "generation collision")
        return destination
    candidate = _candidate_path(cartridge, record["transaction_id"])
    if repair:
        candidate = _ensure_candidate(
            cartridge,
            record,
            capacity_controller=capacity_controller,
            operation_id=operation_id,
        )
        _fullsync_file(candidate, f"transaction:{record['transaction_id']}")
    else:
        try:
            observed = candidate.read_bytes()
        except OSError as error:
            _transaction_reject(
                f"transaction:{record['transaction_id']}", f"candidate is unavailable: {error}"
            )
        if observed != expected:
            _transaction_reject(
                f"transaction:{record['transaction_id']}", "candidate changed after its durable hash"
            )
    missing = _missing_directories(destination.parent)
    transition = CapacityTransition(
        operation_id,
        f"transaction:{record['transaction_id']}:generation-publication",
        declared_writes=len(missing) + 1,
        write_bytes=(*((0,) * len(missing)), 0),
    )

    def publish(claim: CapacityClaim) -> Path:
        for directory in missing:
            execute_claimed_write(claim, directory.mkdir)
            _sync_directory(directory.parent, f"transaction:{record['transaction_id']}")
        try:
            execute_claimed_write(claim, lambda: os.rename(candidate, destination))
        except OSError as error:
            if error.errno == errno.ENOSPC:
                raise
            _transaction_reject(
                f"transaction:{record['transaction_id']}",
                f"atomic generation publication failed: {error}",
                "DURABILITY_UNSUPPORTED",
            )
        _sync_directory(destination.parent, f"transaction:{record['transaction_id']}")
        return destination

    return _run_claimed_writes(capacity_controller, transition, publish)


def advance_generation(
    cartridge: str | Path,
    transaction_id: str,
    *,
    capacity_controller: CapacityTransitionController | None = None,
    operation_id: str | None = None,
) -> TransactionState:
    """Execute one idempotent Q25 transition; a fresh process may execute the next transition."""

    cartridge = Path(cartridge)
    record = _load_transaction(cartridge, transaction_id)
    operation_id = operation_id or f"generation-{record['transaction_id']}"
    capacity_controller = _capacity_coordinator(
        cartridge, capacity_controller, operation_id
    )
    step = record["step"]
    object_id = f"transaction:{record['transaction_id']}"

    def write_journal(next_record: dict) -> None:
        _write_transaction(
            cartridge,
            next_record,
            capacity_controller=capacity_controller,
            operation_id=operation_id,
            boundary_id=f"{object_id}:journal:{next_record['step']}",
        )

    if step == len(_TRANSACTION_STATES) - 1:
        generation = _load_generation(
            _generation_path(cartridge, record["candidate_generation"])
        )
        root, _ = _verify_dependency_paths(cartridge, generation["root_digest"])
        _verify_generation_binding(cartridge, generation, root)
        return _public_transaction(record)
    if step == 0:
        _write_candidate(
            cartridge,
            record,
            capacity_controller=capacity_controller,
            operation_id=operation_id,
            boundary_id=f"{object_id}:candidate",
        )
    elif step == 1:
        _ensure_candidate(
            cartridge,
            record,
            capacity_controller=capacity_controller,
            operation_id=operation_id,
        )
    elif step == 2:
        _fullsync_file(_ensure_candidate(cartridge, record), object_id)
    elif step == 3:
        _verify_dependency_paths(cartridge, record["candidate_root"])
    elif step == 4:
        record = {**record, "step": 5, "state": _TRANSACTION_STATES[5]}
        write_journal(record)
        return _public_transaction(record)
    elif step == 5:
        _, paths = _verify_dependency_paths(cartridge, record["candidate_root"])
        directories = tuple(dict.fromkeys(path.parent for path in paths))
        boundaries = (*(("file", path) for path in paths),
                      *(("directory", path) for path in directories))
        cursor = record["dependency_cursor"]
        if cursor < len(boundaries):
            kind, path = boundaries[cursor]
            (_fullsync_file if kind == "file" else _sync_directory)(path, object_id)
            record = {**record, "dependency_cursor": cursor + 1}
        elif cursor == len(boundaries):
            _verify_dependency_paths(cartridge, record["candidate_root"])
            record = {**record, "dependency_cursor": cursor + 1}
        elif cursor == len(boundaries) + 1:
            active = pin_generation(cartridge)
            if ((active.root_digest if active else None) != record["expected_parent_root"]
                    and (active is None or active.generation != record["candidate_generation"])):
                _transaction_reject(object_id, "callable parent changed before generation publication")
            _publish_candidate(
                cartridge,
                record,
                capacity_controller=capacity_controller,
                operation_id=operation_id,
            )
            record = {**record, "step": 6, "state": _TRANSACTION_STATES[6]}
        else:
            _transaction_reject(object_id, "journal dependency cursor exceeds its verified frontier")
        write_journal(record)
        return _public_transaction(record)
    elif step == 6:
        destination = _publish_candidate(
            cartridge,
            record,
            repair=True,
            capacity_controller=capacity_controller,
            operation_id=operation_id,
        )
        _fullsync_file(destination, object_id)
        record = {**record, "step": 7, "state": _TRANSACTION_STATES[7], "pointer_cursor": 1}
        write_journal(record)
        return _public_transaction(record)
    elif step == 7:
        destination = _generation_path(cartridge, record["candidate_generation"])
        if record["pointer_cursor"] == 1:
            _sync_directory(destination.parent, object_id)
            record = {**record, "pointer_cursor": 2}
        elif record["pointer_cursor"] == 2:
            _sync_directory(destination.parent.parent, object_id)
            record = {**record, "pointer_cursor": 3}
        else:
            generation = _load_generation(destination)
            root, _ = _verify_dependency_paths(cartridge, generation["root_digest"])
            _verify_generation_binding(cartridge, generation, root)
            record = {**record, "step": 8, "state": _TRANSACTION_STATES[8]}
        write_journal(record)
        return _public_transaction(record)
    record = {**record, "step": step + 1, "state": _TRANSACTION_STATES[step + 1]}
    write_journal(record)
    return _public_transaction(record)


def commit_generation(
    cartridge: str | Path,
    transaction_id: str,
    candidate_root: str,
    *,
    expected_parent_root: str | None,
    context: TransactionContext | None = None,
    capacity_controller: CapacityTransitionController | None = None,
    operation_id: str | None = None,
) -> GenerationPin:
    """Resume until the exact candidate is a fully synced immutable callable generation."""

    operation_id = operation_id or f"generation-{_transaction_id(transaction_id)}"
    capacity_controller = _capacity_coordinator(
        cartridge, capacity_controller, operation_id
    )
    state = begin_generation(
        cartridge,
        transaction_id,
        candidate_root,
        expected_parent_root=expected_parent_root,
        context=context,
        capacity_controller=capacity_controller,
        operation_id=operation_id,
    )
    while state.state != "COMMITTED":
        state = advance_generation(
            cartridge,
            transaction_id,
            capacity_controller=capacity_controller,
            operation_id=operation_id,
        )
    advance_generation(
        cartridge,
        transaction_id,
        capacity_controller=capacity_controller,
        operation_id=operation_id,
    )
    record = _load_transaction(Path(cartridge), transaction_id)
    return GenerationPin(record["candidate_generation"], record["candidate_id"], candidate_root)


def rollback_generation(
    cartridge: str | Path,
    transaction_id: str,
    *,
    capacity_controller: CapacityCoordinator | None = None,
    operation_id: str | None = None,
) -> GenerationPin:
    """Publish the prior valid root as a new generation while retaining both immutable revisions."""

    cartridge = Path(cartridge)
    generations = _valid_generations(cartridge, True)
    if len(generations) < 2:
        _transaction_reject(
            f"transaction:{transaction_id}", "rollback requires a current and prior valid generation",
            "INVALID_REQUEST",
        )
    current, prior = generations[:2]
    operation_id = operation_id or f"rollback-{_transaction_id(transaction_id)}"
    capacity_controller = _capacity_coordinator(
        cartridge, capacity_controller, operation_id
    )
    return commit_generation(
        cartridge,
        transaction_id,
        prior.root_digest,
        expected_parent_root=current.root_digest,
        capacity_controller=capacity_controller,
        operation_id=operation_id,
    )


def reclaim_capacity(
    cartridge: str | Path,
    capacity_controller: CapacityCoordinator | None = None,
) -> tuple[str, ...]:
    """Inventory and remove only transaction objects that satisfy every Q53 reclaim guard."""

    cartridge = Path(cartridge)
    capacity_controller = _capacity_coordinator(
        cartridge, capacity_controller, "capacity-reclamation"
    )
    recover_generation(cartridge)
    directory = _transactions_path(cartridge)
    if not directory.exists():
        return ()
    records = [_load_transaction(cartridge, path.stem) for path in sorted(directory.glob("*.json"))]
    records_by_id = {record["transaction_id"]: record for record in records}
    referenced_material = {
        _restart_material_path(cartridge, digest)
        for record in records
        for digest in (
            record["resume"]["statistics_digest"],
            record["resume"]["rng_state_digest"],
        )
        if digest is not None
    }
    any_active_claim = bool(capacity_controller.active_claims())
    candidates: list[tuple[Path, ReclaimableObject]] = []
    for path in sorted(item for item in directory.rglob("*") if item.is_file()):
        is_atomic_temporary = path.name.startswith(".") and path.name.endswith(".pending")
        is_candidate = path.parent == directory and path.name.endswith(".generation-candidate")
        if not (is_atomic_temporary or is_candidate):
            continue
        transaction_id = None
        if is_candidate:
            transaction_id = path.name.removesuffix(".generation-candidate")
        elif path.parent == directory:
            inner = path.name.removeprefix(".").removesuffix(".pending")
            if inner.endswith(".json"):
                transaction_id = inner.removesuffix(".json")
        record = records_by_id.get(transaction_id)
        active_transaction = record is not None and record["step"] < 8
        journal_reference = (
            record is not None
            or any(
                path == material.with_name(f".{material.name}.pending")
                for material in referenced_material
            )
        )
        candidate = ReclaimableObject(
            object_id=str(path.relative_to(cartridge)),
            cassette_owned=True,
            pinned=False,
            reachable_from_retained_root=False,
            rollback_retained=False,
            retention_class="REPRODUCIBLE" if is_candidate else "TEMPORARY",
            active_claim_reference=any_active_claim,
            active_transaction_reference=active_transaction,
            active_journal_reference=journal_reference,
        )
        candidates.append((path, candidate))
    selected = {
        candidate.object_id
        for candidate in select_reclaimable_objects(
            tuple(candidate for _, candidate in candidates)
        )
    }
    removed = []
    for path, candidate in candidates:
        if candidate.object_id not in selected:
            continue
        try:
            path.unlink()
        except OSError as error:
            _transaction_reject(f"transaction:{path.name}", f"temporary reclamation failed: {error}")
        removed.append(path.name)
    if removed:
        _sync_directory(directory, "transactions:garbage-collection")
    return tuple(removed)


def collect_garbage(
    cartridge: str | Path,
    capacity_controller: CapacityCoordinator | None = None,
) -> tuple[str, ...]:
    """Run the Q53 reclaim inventory without considering caller-authored eligibility flags."""

    return reclaim_capacity(cartridge, capacity_controller)


def _integrity_reject(object_id: str, detail: str, code: str = "ROOT_INVALID") -> None:
    raise CassetteError(
        code=code,
        object_id=object_id,
        failed_invariant="Q62: verify before use and restore the original content identity",
        retryability="retryable" if code in {"PAGE_CORRUPT", "SOURCE_UNAVAILABLE"} else "terminal",
        detail=detail,
    )


def _repair_manifest_path(cartridge: Path, root_digest: str) -> Path:
    return cartridge / "repair" / f"{_content_hex(root_digest, root_digest)}.json"


def _repair_manifest_replica_path(cartridge: Path, root_digest: str) -> Path:
    return cartridge / "repair" / "manifests" / _content_hex(root_digest, root_digest)


def _repair_object_path(cartridge: Path, digest: str) -> Path:
    return cartridge / "repair" / "objects" / _content_hex(digest, digest)


def _portable_directory_sync(path: Path, object_id: str) -> None:
    try:
        descriptor = os.open(path, os.O_RDONLY)
        try:
            os.fsync(descriptor)
        finally:
            os.close(descriptor)
    except OSError as error:
        if error.errno == errno.ENOSPC:
            raise
        _integrity_reject(object_id, f"repair directory sync failed for {path.name!r}: {error}")


def _quarantine_target(path: Path, object_id: str) -> Path | None:
    """Return the immutable quarantine name for an existing corrupt object."""

    if not path.exists():
        return None
    try:
        payload = path.read_bytes()
        observed = digest_bytes(payload)[7:]
        directory = path.parents[1] / "quarantine"
        return directory / f"{path.parent.name}-{path.name}-{observed}"
    except OSError as error:
        _integrity_reject(object_id, f"corrupt object quarantine failed: {error}")


def _replace_exact(
    path: Path,
    payload: bytes,
    expected_digest: str,
    object_id: str,
    *,
    capacity_controller: CapacityCoordinator,
    operation_id: str,
) -> None:
    if digest_bytes(payload) != expected_digest:
        _integrity_reject(object_id, "repair candidate does not match the original digest")
    if not isinstance(capacity_controller, CapacityCoordinator):
        _capacity_reject(operation_id, "repair requires the concrete capacity coordinator", "INVALID_REQUEST")
    if path.exists() and path.read_bytes() == payload:
        return
    temporary = path.with_name(f".{path.name}.repair-pending")
    try:
        if not temporary.exists() or temporary.read_bytes() != payload:
            temporary.unlink(missing_ok=True)
            _claimed_durable_replace(
                capacity_controller,
                operation_id,
                f"{object_id}:repair-material",
                temporary,
                payload,
                object_id,
                "payload_bytes",
            )
        if temporary.read_bytes() != payload:
            _integrity_reject(object_id, "repair candidate changed during readback")

        quarantine = _quarantine_target(path, object_id)
        missing = () if quarantine is None else _missing_directories(quarantine.parent)
        link_required = quarantine is not None and not quarantine.exists()
        write_bytes = (*((0,) * len(missing)), *((0,) if link_required else ()), 0)
        transition = CapacityTransition(
            operation_id,
            f"{object_id}:repair-publication",
            declared_writes=len(write_bytes),
            write_bytes=write_bytes,
        )

        def publish(claim: CapacityClaim) -> None:
            for directory in missing:
                execute_claimed_write(claim, directory.mkdir)
                _portable_directory_sync(directory.parent, object_id)
            if link_required:
                execute_claimed_write(claim, lambda: os.link(path, quarantine))
                _portable_directory_sync(quarantine.parent, object_id)
            execute_claimed_write(claim, lambda: os.replace(temporary, path))
            _portable_directory_sync(path.parent, object_id)

        _run_claimed_writes(capacity_controller, transition, publish)
    except CassetteError:
        raise
    except OSError as error:
        if error.errno == errno.ENOSPC:
            raise
        _integrity_reject(object_id, f"exact repair replacement failed: {error}")


def _xor_payloads(payloads: tuple[bytes, ...], length: int) -> bytes:
    output = bytearray()
    for offset in range(0, length, 64 * 1024):
        width = min(64 * 1024, length - offset)
        value = 0
        for payload in payloads:
            value ^= int.from_bytes(payload[offset:offset + width], "little")
        output.extend(value.to_bytes(width, "little"))
    return bytes(output)


def _decode_root_copy(payload: bytes, root_digest: str, locations: dict[str, PageLocation]) -> dict:
    try:
        root = json.loads(payload, object_pairs_hook=_unique_object)
    except (UnicodeDecodeError, json.JSONDecodeError, ValueError) as error:
        _integrity_reject(f"root:{root_digest}", f"repair root copy is malformed: {error}")
    if digest_bytes(payload) != root_digest or canonical_bytes(root) != payload:
        _integrity_reject(f"root:{root_digest}", "repair root copy does not match its identity")
    _verify_root(root, root_digest, locations)
    return root


def _read_repair_object(cartridge: Path, digest: str, description: str) -> bytes:
    path = _repair_object_path(cartridge, digest)
    try:
        payload = path.read_bytes()
    except OSError as error:
        _integrity_reject(description, f"verified repair object is unavailable: {error}", "SOURCE_UNAVAILABLE")
    if digest_bytes(payload) != digest:
        _integrity_reject(description, "verified repair object does not match its identity", "PAGE_CORRUPT")
    return payload


def _decode_repair_manifest(payload: bytes) -> dict:
    envelope = json.loads(payload, object_pairs_hook=_unique_object)
    if (not isinstance(envelope, dict) or set(envelope) != {"digest", "record"}
            or canonical_bytes(envelope) != payload
            or not isinstance(envelope["record"], dict)
            or envelope["digest"] != digest_bytes(canonical_bytes(envelope["record"]))):
        raise ValueError("repair manifest envelope is not exact canonical content")
    return envelope["record"]


def _repair_record(
    cartridge: Path, root_digest: str
) -> tuple[dict, bytes, bytes, dict[str, PageLocation], bytes, str, bool]:
    object_id = f"repair:{root_digest}"
    try:
        manifest_payload = _repair_manifest_replica_path(cartridge, root_digest).read_bytes()
        record = _decode_repair_manifest(manifest_payload)
    except (OSError, UnicodeDecodeError, json.JSONDecodeError, ValueError) as error:
        _integrity_reject(object_id, f"verified repair manifest copy is unavailable or malformed: {error}")
    try:
        primary_payload = _repair_manifest_path(cartridge, root_digest).read_bytes()
        primary_valid = primary_payload == manifest_payload
    except OSError:
        primary_valid = False
    manifest_digest = digest_bytes(manifest_payload)
    if set(record) != {"root_digest", "index_digest", "pages", "stripes"}:
        _integrity_reject(object_id, "repair manifest has an incorrect field set")
    if record["root_digest"] != root_digest:
        _integrity_reject(object_id, "repair manifest names another root")
    root_copy = _read_repair_object(cartridge, root_digest, f"root-copy:{root_digest}")
    index_digest = record["index_digest"]
    _content_hex(index_digest, object_id)
    index_copy = _read_repair_object(cartridge, index_digest, f"index-copy:{root_digest}")
    locations = _decode_index(index_copy, root_digest)
    root = _decode_root_copy(root_copy, root_digest, locations)
    expected_pages = [
        {
            "page_digest": location.page_digest,
            "segment_id": location.segment_id,
            "offset": location.offset,
            "length": location.length,
            "parity_digest": next(
                (stripe["parity_digest"] for stripe in record["stripes"]
                 if location.page_digest in stripe.get("page_digests", [])),
                None,
            ),
        }
        for location in sorted(locations.values(), key=lambda item: item.page_digest)
    ]
    if record["pages"] != expected_pages or any(page["parity_digest"] is None for page in expected_pages):
        _integrity_reject(object_id, "repair page map does not match the immutable root and index")
    grouped = {}
    for location in locations.values():
        grouped.setdefault(location.segment_id, []).append(location)
    expected_stripes = []
    for segment_id, members in sorted(grouped.items()):
        members.sort(key=lambda item: item.offset)
        matching = [
            stripe for stripe in record["stripes"] if stripe.get("segment_id") == segment_id
        ]
        if len(matching) != 1:
            _integrity_reject(object_id, "repair manifest requires one parity stripe per segment")
        stripe = matching[0]
        if set(stripe) != {"segment_id", "page_digests", "lengths", "parity_digest", "length"}:
            _integrity_reject(object_id, "parity stripe has an incorrect field set")
        expected = {
            "segment_id": segment_id,
            "page_digests": [member.page_digest for member in members],
            "lengths": [member.length for member in members],
            "parity_digest": stripe["parity_digest"],
            "length": max(member.length for member in members),
        }
        _content_hex(stripe["parity_digest"], object_id)
        expected_stripes.append(expected)
    if record["stripes"] != expected_stripes:
        _integrity_reject(object_id, "repair parity map does not match physical segment membership")
    return (
        record,
        root_copy,
        index_copy,
        locations,
        manifest_payload,
        manifest_digest,
        primary_valid,
    )


def _repair_set_candidate(
    cartridge: Path, root_digest: str
) -> tuple[dict[str, bytes], bytes, str, str, tuple[dict, ...]]:
    """Build the exact immutable Q62 repair transition before a claim permits its writes."""

    _verify_dependency_paths(cartridge, root_digest)
    locations = _read_index(cartridge, root_digest)
    root_payload = (cartridge / "roots" / _content_hex(root_digest, root_digest)).read_bytes()
    index_payload = _index_path(cartridge, root_digest).read_bytes()
    index_digest = digest_bytes(index_payload)
    grouped = {}
    for location in locations.values():
        grouped.setdefault(location.segment_id, []).append(location)
    stripes = []
    parity_payloads = {}
    page_to_parity = {}
    for segment_id, members in sorted(grouped.items()):
        members.sort(key=lambda item: item.offset)
        payloads = tuple(_read_page(cartridge, member) for member in members)
        length = max(member.length for member in members)
        parity = _xor_payloads(payloads, length)
        parity_digest = digest_bytes(parity)
        parity_payloads[parity_digest] = parity
        for member in members:
            page_to_parity[member.page_digest] = parity_digest
        stripes.append({
            "segment_id": segment_id,
            "page_digests": [member.page_digest for member in members],
            "lengths": [member.length for member in members],
            "parity_digest": parity_digest,
            "length": length,
        })
    pages = [
        {
            "page_digest": location.page_digest,
            "segment_id": location.segment_id,
            "offset": location.offset,
            "length": location.length,
            "parity_digest": page_to_parity[location.page_digest],
        }
        for location in sorted(locations.values(), key=lambda item: item.page_digest)
    ]
    record = {
        "root_digest": root_digest,
        "index_digest": index_digest,
        "pages": pages,
        "stripes": stripes,
    }
    _, manifest_payload = _envelope(record)
    manifest_digest = digest_bytes(manifest_payload)
    objects = {root_digest: root_payload, index_digest: index_payload, **parity_payloads}
    return objects, manifest_payload, manifest_digest, index_digest, tuple(stripes)


def repair_set_shape(cartridge: str | Path, root_digest: str) -> dict[str, int]:
    """Return the exact next-transition bytes for Q62 repair material without writing it."""

    objects, manifest_payload, _, _, _ = _repair_set_candidate(Path(cartridge), root_digest)
    return {
        "payload_bytes": _capacity_sum(
            (*[len(payload) for payload in objects.values()], 2 * len(manifest_payload)), root_digest
        )
    }


def create_repair_set(
    cartridge: str | Path,
    root_digest: str,
    capacity_controller: CapacityTransitionController,
) -> RepairSet:
    """Create Q62 replicas through separate store-owned durable transitions."""

    if not isinstance(capacity_controller, CapacityCoordinator):
        _capacity_reject("repair-set", "repair set requires a next-transition controller", "INVALID_REQUEST")
    cartridge = Path(cartridge)
    objects, manifest_payload, manifest_digest, index_digest, stripes = _repair_set_candidate(
        cartridge, root_digest
    )
    operation_id = f"repair-set-{root_digest[7:]}"

    def replace(path: Path, payload: bytes, digest: str, object_id: str) -> None:
        if path.exists() and path.read_bytes() == payload:
            return
        _replace_exact(
            path,
            payload,
            digest,
            object_id,
            capacity_controller=capacity_controller,
            operation_id=operation_id,
        )

    for digest, payload in objects.items():
        replace(_repair_object_path(cartridge, digest), payload, digest, f"repair-object:{digest}")
    replace(
        _repair_manifest_replica_path(cartridge, root_digest),
        manifest_payload,
        manifest_digest,
        f"manifest-copy:{root_digest}",
    )
    replace(
        _repair_manifest_path(cartridge, root_digest),
        manifest_payload,
        manifest_digest,
        f"repair:{root_digest}",
    )
    _repair_record(cartridge, root_digest)
    required = _capacity_sum(
        (*[len(payload) for payload in objects.values()], 2 * len(manifest_payload)), root_digest
    )
    return RepairSet(
        root_digest,
        manifest_digest,
        index_digest,
        tuple(stripe["parity_digest"] for stripe in stripes),
        required,
    )


def _transition(
    states: dict[str, str], transitions: list[tuple[str, str, str]], object_id: str, state: str
) -> None:
    prior = states.setdefault(object_id, "VALID")
    if state not in _INTEGRITY_STATES or state not in _INTEGRITY_TRANSITIONS[prior]:
        _integrity_reject(object_id, f"illegal integrity transition {prior} -> {state}")
    states[object_id] = state
    transitions.append((object_id, prior, state))


def _mark_corrupt(
    states: dict[str, str], transitions: list[tuple[str, str, str]], object_id: str
) -> None:
    for state in ("SUSPECT", "VERIFYING", "CORRUPT"):
        _transition(states, transitions, object_id, state)


def _normalize_source_pages(source_pages: Mapping[str, bytes] | None) -> dict[str, bytes]:
    if source_pages is None:
        return {}
    if not isinstance(source_pages, Mapping):
        _integrity_reject("repair:source", "source_pages must map page digests to bytes", "INVALID_REQUEST")
    normalized = {}
    for digest, payload in source_pages.items():
        if (not isinstance(digest, str) or not isinstance(payload, bytes)
                or digest_bytes(payload) != digest):
            _integrity_reject("repair:source", "source page does not match its declared digest", "INVALID_REQUEST")
        normalized[digest] = payload
    return normalized


def repair_replacement_shape(cartridge: str | Path, root_digest: str) -> dict[str, int]:
    """Return the exact next Q62 replacement transition without changing repair state."""

    _, root_copy, index_copy, locations, manifest_payload, _, _ = _repair_record(
        Path(cartridge), root_digest
    )
    extent = max(
        len(root_copy),
        len(index_copy),
        len(manifest_payload),
        *(sum(location.length for location in locations.values() if location.segment_id == segment_id)
          for segment_id in {location.segment_id for location in locations.values()}),
    )
    return {"payload_bytes": extent}


def _integrity_operation(
    cartridge: Path,
    root_digest: str,
    *,
    repair: bool,
    capacity_controller: CapacityTransitionController | None,
    source_pages: Mapping[str, bytes] | None,
) -> IntegrityReport:
    (
        record,
        root_copy,
        index_copy,
        locations,
        manifest_payload,
        manifest_digest,
        manifest_valid,
    ) = _repair_record(cartridge, root_digest)
    if repair:
        if not isinstance(capacity_controller, CapacityCoordinator):
            _capacity_reject("repair", "repair requires a next-transition controller", "INVALID_REQUEST")

    def replace(path: Path, payload: bytes, digest: str, object_id: str) -> None:
        if path.exists() and path.read_bytes() == payload:
            return
        if capacity_controller is None:
            _integrity_reject(object_id, "repair controller is absent", "INVALID_REQUEST")
        _replace_exact(
            path,
            payload,
            digest,
            object_id,
            capacity_controller=capacity_controller,
            operation_id=f"repair-{root_digest[7:]}",
        )
    sources = _normalize_source_pages(source_pages)
    states = {}
    transitions = []
    required_pages = tuple(sorted(locations))
    manifest_id = f"manifest:{root_digest}"
    root_id = f"root:{root_digest}"
    index_id = f"index:{root_digest}"
    states[manifest_id] = states[root_id] = states[index_id] = "VALID"
    for digest in required_pages:
        states[f"page:{digest}"] = "VALID"
    for stripe in record["stripes"]:
        states[f"parity:{stripe['parity_digest']}"] = "VALID"

    if not manifest_valid:
        _mark_corrupt(states, transitions, manifest_id)
        if repair:
            _transition(states, transitions, manifest_id, "REPAIRING")
            replace(
                _repair_manifest_path(cartridge, root_digest),
                manifest_payload,
                manifest_digest,
                manifest_id,
            )
            _transition(states, transitions, manifest_id, "VALID")

    root_path = cartridge / "roots" / _content_hex(root_digest, root_digest)
    index_path = _index_path(cartridge, root_digest)
    for object_id, path, payload, digest in (
        (root_id, root_path, root_copy, root_digest),
        (index_id, index_path, index_copy, record["index_digest"]),
    ):
        try:
            valid = path.read_bytes() == payload
        except OSError:
            valid = False
        if not valid:
            _mark_corrupt(states, transitions, object_id)
            if repair:
                _transition(states, transitions, object_id, "REPAIRING")
                replace(path, payload, digest, object_id)
                _transition(states, transitions, object_id, "VALID")

    # Q47/Q62: verification retains no model pages; repair retains only its current stripe.
    for stripe in record["stripes"]:
        parity_digest = stripe["parity_digest"]
        parity_id = f"parity:{parity_digest}"
        parity_path = _repair_object_path(cartridge, parity_digest)
        try:
            parity_valid = parity_path.stat().st_size == stripe["length"] and _file_digest(parity_path) == parity_digest
        except OSError:
            parity_valid = False
        if not parity_valid:
            _mark_corrupt(states, transitions, parity_id)
        segment_id = stripe["segment_id"]
        segment_path = cartridge / "segments" / _content_hex(segment_id, segment_id)
        segment_state = f"segment:{segment_id}"
        try:
            segment_valid = _file_digest(segment_path) == segment_id
        except OSError:
            segment_valid = False
        if not segment_valid:
            states[segment_state] = "VALID"
            _mark_corrupt(states, transitions, segment_state)
        members = [locations[digest] for digest in stripe["page_digests"]]
        page_payloads = {}
        corrupt_pages = []
        for location in members:
            try:
                payload = _read_page(cartridge, location)
                if repair:
                    page_payloads[location.page_digest] = payload
                del payload
            except CassetteError:
                _mark_corrupt(states, transitions, f"page:{location.page_digest}")
                corrupt_pages.append(location.page_digest)
        if not repair:
            continue
        for digest in sorted(corrupt_pages):
            object_id = f"page:{digest}"
            _transition(states, transitions, object_id, "REPAIRING")
            length = locations[digest].length
            candidate = None
            try:
                local = _repair_object_path(cartridge, digest).read_bytes()
                if len(local) == length and digest_bytes(local) == digest:
                    candidate = local
                del local
            except OSError:
                pass
            source = sources.get(digest)
            if candidate is None and source is not None and len(source) == length:
                candidate = source
            peers = [item for item in stripe["page_digests"] if item != digest]
            if candidate is None and parity_valid and all(peer in page_payloads for peer in peers):
                candidate = _xor_payloads(
                    (parity_path.read_bytes(), *[page_payloads[peer] for peer in peers]),
                    stripe["length"],
                )[:length]
            if candidate is not None and digest_bytes(candidate) == digest:
                page_payloads[digest] = candidate
            else:
                _transition(states, transitions, object_id, "UNAVAILABLE")
            del candidate
        if not segment_valid and all(member.page_digest in page_payloads for member in members):
            cursor = 0
            payload = bytearray()
            for member in members:
                if member.offset != cursor:
                    _integrity_reject(segment_state, "segment page intervals are discontinuous")
                payload.extend(page_payloads[member.page_digest])
                cursor += member.length
            _transition(states, transitions, segment_state, "REPAIRING")
            replace(segment_path, bytes(payload), segment_id, segment_state)
            del payload
            _transition(states, transitions, segment_state, "VALID")
            for member in members:
                object_id = f"page:{member.page_digest}"
                if states[object_id] == "REPAIRING":
                    _transition(states, transitions, object_id, "VALID")
        if not parity_valid:
            _transition(states, transitions, parity_id, "REPAIRING")
            if all(page in page_payloads for page in stripe["page_digests"]):
                payload = _xor_payloads(tuple(page_payloads.values()), stripe["length"])
                if digest_bytes(payload) == parity_digest:
                    replace(parity_path, payload, parity_digest, parity_id)
                    _transition(states, transitions, parity_id, "VALID")
                else:
                    _transition(states, transitions, parity_id, "UNAVAILABLE")
                del payload
            else:
                _transition(states, transitions, parity_id, "UNAVAILABLE")
        page_payloads.clear()

    unavailable = {
        digest for digest in required_pages
        if states[f"page:{digest}"] in {"CORRUPT", "UNAVAILABLE"}
    }
    if any(states[object_id] != "VALID" for object_id in (manifest_id, root_id, index_id)):
        unavailable.update(required_pages)
    if repair and not unavailable:
        load_root(cartridge, root_digest)
        for location in locations.values():
            _read_page(cartridge, location)
    return IntegrityReport(
        root_digest,
        tuple(sorted(states.items())),
        tuple(transitions),
        tuple(sorted(unavailable)),
    )


def verify_revision(cartridge: str | Path, root_digest: str) -> IntegrityReport:
    """Run Q62 verification without changing a corrupt object."""

    return _integrity_operation(
        Path(cartridge), root_digest, repair=False, capacity_controller=None, source_pages=None
    )


def repair_revision(
    cartridge: str | Path,
    root_digest: str,
    capacity_controller: CapacityTransitionController,
    *,
    source_pages: Mapping[str, bytes] | None = None,
) -> IntegrityReport:
    """Repair exact Q62 identities through store-owned durable transitions."""

    if not isinstance(capacity_controller, CapacityCoordinator):
        _capacity_reject("repair", "repair requires a next-transition controller", "INVALID_REQUEST")
    return _integrity_operation(
        Path(cartridge),
        root_digest,
        repair=True,
        capacity_controller=capacity_controller,
        source_pages=source_pages,
    )


def require_revision(cartridge: str | Path, root_digest: str) -> IntegrityReport:
    """Reject a new run unless every potentially addressable page is presently valid."""

    report = verify_revision(cartridge, root_digest)
    if report.unavailable_pages:
        joined = ",".join(report.unavailable_pages)
        object_id = (
            f"page:{report.unavailable_pages[0]}"
            if len(report.unavailable_pages) == 1 else f"pages:{joined}"
        )
        _integrity_reject(
            object_id, f"unavailable potentially addressable pages: {joined}", "PAGE_CORRUPT"
        )
    return report


def commit_runtime_state(
    cartridge: str | Path,
    parent_root_digest: str,
    session_id: str,
    payload: bytes,
    *,
    capacity_controller: CapacityCoordinator,
) -> GenerationPin:
    """Q20/Q63: publish one native context through the existing page/root/generation transaction."""
    cartridge = Path(cartridge)
    _transaction_id(session_id)
    if not isinstance(payload, bytes) or not payload:
        _q57_reject(session_id, "runtime context must contain nonempty bytes", "INVALID_REQUEST")
    parent = load_root(cartridge, parent_root_digest)
    if not parent["plans"] or parent["plans"][0].get("version") != "native-v1":
        _q57_reject(session_id, "runtime context requires an ordinary-source native plan", "CAPABILITY_MISMATCH")
    material, identity_record = _material_from_provenance(parent["provenance"], parent_root_digest)
    transaction_id = "native-" + digest_bytes(canonical_bytes({
        "parent": parent_root_digest, "session": session_id, "payload": digest_bytes(payload),
    })).split(":")[1]
    pages = tuple(payload[offset:offset + PAGE_BYTES] for offset in range(0, len(payload), PAGE_BYTES))
    additions = stage_training_pages(
        cartridge, pages, capacity_controller=capacity_controller,
        operation_id=session_id, boundary_id=transaction_id,
    )
    locations = _read_index(cartridge, parent_root_digest)
    locations.update({item.page_digest: item for item in additions})
    name = "state." + session_id
    maps = [item for item in parent["tensor_maps"] if item["semantic_tensor_id"] != name]
    spans = tuple(TensorSpan(digest_bytes(page), 0, len(page), offset * PAGE_BYTES)
                  for offset, page in enumerate(pages))
    maps.append(TensorMap(name, (len(payload),), "U8", spans).record())
    required = {span["page_digest"] for item in maps for span in item["spans"]}
    required.update(page for delta in parent["deltas"] for page in delta["ordered_page_digests"])
    candidate = _write_cartridge_root(
        cartridge, material, identity_record, parent["provenance"]["containers"],
        sorted(maps, key=lambda item: item["semantic_tensor_id"]),
        tuple(locations[key] for key in sorted(required)), parent["plans"], parent["deltas"],
        durable=True, capacity_controller=capacity_controller, operation_id=session_id,
        boundary_id=transaction_id,
    )
    return commit_generation(
        cartridge, transaction_id, candidate, expected_parent_root=parent_root_digest,
        capacity_controller=capacity_controller, operation_id=session_id,
    )
