# test_page_trace.py — Q42 build-instruction instrumentation: opt-in captured page traces (Q19/Q42); depends on test_s05_store.py, test_l02_native.py, pager.py, store.py.
"""Verify the env-gated page-trace instrumentation on a real small cartridge."""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from test_s05_store import _identity, _write_safetensors
from store import PAGE_BYTES, import_safetensors, page_locations, read_tensor


def _build(tmp_path):
    """Import the s05 three-tensor fixture with its page-crossing tensor."""

    head = b"A" * (PAGE_BYTES - 3)
    crossing = b"0123456789"
    tail = b"B" * 13
    first_source = tmp_path / "model-00001-of-00002.safetensors"
    second_source = tmp_path / "model-00002-of-00002.safetensors"
    _write_safetensors(first_source, (
        ("head", "U8", (len(head),), head), ("crossing", "U8", (len(crossing),), crossing)))
    _write_safetensors(second_source, (("tail", "U8", (len(tail),), tail),))
    cartridge = tmp_path / "cartridge"
    root_digest = import_safetensors(
        {second_source.name: second_source, first_source.name: first_source},
        cartridge, _identity(first_source, second_source))
    return cartridge, root_digest, head, crossing, tail


def test_q42_page_trace_records_verified_order_without_changing_reads(tmp_path, monkeypatch):
    """Q42 build_instruction: the opt-in trace records ordered physical page reads and the
    traced read returns bytes identical to the untraced read; the untraced path changes nothing."""

    cartridge, root_digest, head, crossing, tail = _build(tmp_path)
    trace = tmp_path / "trace.jsonl"

    monkeypatch.delenv("CASSETTE_PAGE_TRACE", raising=False)
    untraced = read_tensor(cartridge, root_digest, "crossing")
    assert not trace.exists(), "an unset trace environment must not create the file"

    monkeypatch.setenv("CASSETTE_PAGE_TRACE", str(trace))
    traced = read_tensor(cartridge, root_digest, "crossing")
    assert traced == untraced == crossing

    events = [json.loads(line) for line in trace.read_text(encoding="utf-8").splitlines()]
    locations = {loc.page_digest: loc for loc in page_locations(cartridge, root_digest)}
    assert len(events) >= 2, "the crossing tensor spans more than one page"
    assert [event["seq"] for event in events] == list(range(len(events)))
    for event in events:
        assert event["root_digest"] == root_digest and event["tensor"] == "crossing"
        location = locations[event["page_digest"]]
        assert event["page_read"]["segment_id"] == location.segment_id
        assert event["page_read"]["segment_offset"] == location.offset
        assert event["page_read"]["length"] == location.length
    cursor = 0
    for event in events:
        assert event["tensor_bytes"]["start"] == cursor
        cursor = event["tensor_bytes"]["end"]
        assert event["tensor_bytes"]["end"] > event["tensor_bytes"]["start"]
    assert cursor == len(crossing)

    # A bounded interval read records exactly the delivered interval.
    trace.write_text("", encoding="utf-8")
    partial = read_tensor(cartridge, root_digest, "head", offset=7, length=11)
    assert partial == head[7:18]
    events = [json.loads(line) for line in trace.read_text(encoding="utf-8").splitlines()]
    assert events[0]["seq"] == 0 and len(events) == 1
    assert events[0]["tensor_bytes"] == {"start": 7, "end": 18}

    # A subsequent tensor read continues the file-scoped sequence.
    assert read_tensor(cartridge, root_digest, "tail") == tail
    events = [json.loads(line) for line in trace.read_text(encoding="utf-8").splitlines()]
    assert [event["seq"] for event in events] == [0, 1]
    assert events[1]["tensor"] == "tail"


def test_q42_page_trace_write_failure_is_typed_not_silent(tmp_path, monkeypatch):
    """Q42/Q20: an impossible trace target terminates with the typed INVALID_REQUEST error."""

    cartridge, root_digest, _head, _crossing, _tail = _build(tmp_path)
    monkeypatch.setenv("CASSETTE_PAGE_TRACE", str(tmp_path / "absent-dir" / "trace.jsonl"))
    with pytest.raises(Exception) as failed:
        read_tensor(cartridge, root_digest, "tail")
    assert failed.value.code == "INVALID_REQUEST"
    assert "page trace write failed" in failed.value.detail

def test_q42_page_trace_append_does_not_rescan_growing_log(tmp_path, monkeypatch):
    """Q42 build_instruction: appends use the sequence memo, so a growing log is not rescanned per
    event; only first sight, truncation, or replacement rescans."""

    cartridge, root_digest, _head, _crossing, _tail = _build(tmp_path)
    trace = tmp_path / "trace.jsonl"
    monkeypatch.setenv("CASSETTE_PAGE_TRACE", str(trace))

    read_tensor(cartridge, root_digest, "tail")
    read_tensor(cartridge, root_digest, "tail")
    events = [json.loads(line) for line in trace.read_text(encoding="utf-8").splitlines()]
    assert [event["seq"] for event in events] == [0, 1]

    # Foreign bytes appended by anyone else must not trigger a recount: a rescan here would
    # have counted the three foreign lines and produced seq 5 instead of 2.
    with trace.open("a", encoding="utf-8") as handle:
        handle.write("foreign-1\nforeign-2\nforeign-3\n")
    read_tensor(cartridge, root_digest, "tail")
    events = [json.loads(line) for line in trace.read_text(encoding="utf-8").splitlines()
              if line.startswith("{")]
    assert [event["seq"] for event in events] == [0, 1, 2], "a rescan of the growing log would yield 5"

    # Truncation is the one state that legitimately rescans and reanchors numbering.
    trace.write_text("", encoding="utf-8")
    read_tensor(cartridge, root_digest, "tail")
    read_tensor(cartridge, root_digest, "tail")
    events = [json.loads(line) for line in trace.read_text(encoding="utf-8").splitlines()]
    assert [event["seq"] for event in events] == [0, 1]


def _events(trace):
    return [json.loads(line) for line in trace.read_text(encoding="utf-8").splitlines()] if trace.exists() else []


def test_q42_page_trace_records_recovery_and_preload_weight_reads_once(tmp_path, monkeypatch):
    """Q42 build_instruction (captured native page traces) / Q60 / Q47: the recovery rehash that hands
    pages to the runtime and the native preload, the paths that move model weights off the drive,
    record each physical read once, under the reading root, at its true index location; the unset
    trace changes nothing and a proved, cached segment records no fabricated read."""

    import store as store_module
    from pager import NativeTransformer
    from store import digest_bytes, recover_generation
    from test_l02_native import PROFILE, _case

    with _case(tmp_path, "dense") as (cartridge, _owner, root, *_rest):
        index = {location.page_digest: location for location in page_locations(cartridge, root)}
        request = digest_bytes(b"page-trace")
        monkeypatch.delenv("CASSETTE_PAGE_TRACE", raising=False)
        recovered_runtime = NativeTransformer(cartridge, root, PROFILE, "page-trace-recovery", request)
        preload_runtime = NativeTransformer(cartridge, root, PROFILE, "page-trace-preload", request)
        preload_runtime._plan_preload()
        weight_pages = set(preload_runtime._page_users)
        assert weight_pages and weight_pages <= set(index), "the fixture's weights live on indexed pages"

        # Unset: recovery delivers pages and no trace file appears anywhere in the scratch tree.
        trace = tmp_path / "recovery.jsonl"
        store_module._VERIFIED_SEGMENTS.clear()
        untraced = []
        assert recover_generation(cartridge, page_sink=lambda digest, page: untraced.append((digest, page))).root_digest == root
        assert not trace.exists() and not list(tmp_path.glob("*.jsonl"))

        # Recovery rehash: one segment_read per drive request, each page proved and listed exactly once.
        monkeypatch.setenv("CASSETTE_PAGE_TRACE", str(trace))
        store_module._VERIFIED_SEGMENTS.clear()
        delivered = []
        sink = lambda digest, page: (delivered.append((digest, page)), recovered_runtime.accept_page(digest, page))
        assert recover_generation(cartridge, page_sink=sink).root_digest == root
        assert delivered == untraced, "tracing must not change which bytes recovery delivers, or their order"
        events = _events(trace)
        assert events and [event["seq"] for event in events] == list(range(len(events)))
        assert all(event["kind"] == "segment_read" and event["root_digest"] == root and "tensor" not in event
                   for event in events)
        listed = [page for event in events for page in event["pages"]]
        assert sorted(listed) == sorted(index), "every indexed page is attributed to exactly one request"
        for segment_id in sorted({location.segment_id for location in index.values()}):
            cursor = 0
            for event in (item for item in events if item["page_read"]["segment_id"] == segment_id):
                assert event["page_read"]["segment_offset"] == cursor and event["page_read"]["length"] > 0
                cursor += event["page_read"]["length"]
                for page in event["pages"]:
                    location = index[page]
                    assert location.segment_id == segment_id
                    assert event["page_read"]["segment_offset"] < location.offset + location.length <= cursor
            assert cursor == (cartridge / "segments" / segment_id[len("blake3:"):]).stat().st_size

        # A segment already proved in this process is not read again, so nothing is recorded.
        assert recover_generation(cartridge, page_sink=sink).root_digest == root
        assert len(_events(trace)) == len(events)
        # The recovery handed every weight over; preload has nothing left to read and records nothing.
        assert all(name in recovered_runtime._weights for users in recovered_runtime._page_users.values()
                   for name, *_ in users)
        recovered_runtime.preload()
        assert len(_events(trace)) == len(events), "a page already delivered must not be read or counted twice"

        # Native preload without recovery: one page_read per weight page, in drive order, at its index location.
        preload_trace = tmp_path / "preload.jsonl"
        monkeypatch.setenv("CASSETTE_PAGE_TRACE", str(preload_trace))
        preload_runtime.preload()
        reads = _events(preload_trace)
        assert [event["seq"] for event in reads] == list(range(len(reads)))
        assert {event["page_digest"] for event in reads} == weight_pages and len(reads) == len(weight_pages)
        for event in reads:
            location = index[event["page_digest"]]
            assert event["kind"] == "page_read" and event["root_digest"] == root and "tensor" not in event
            assert event["page_read"] == {"segment_id": location.segment_id, "segment_offset": location.offset,
                                          "length": location.length}
        assert [(event["page_read"]["segment_id"], event["page_read"]["segment_offset"]) for event in reads] == sorted(
            (event["page_read"]["segment_id"], event["page_read"]["segment_offset"]) for event in reads)
        assert set(preload_runtime._weights) == set(recovered_runtime._weights)
        assert all(preload_runtime._weights[name].tolist() == recovered_runtime._weights[name].tolist()
                   for name in preload_runtime._weights)
