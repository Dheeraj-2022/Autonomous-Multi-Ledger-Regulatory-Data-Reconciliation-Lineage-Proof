"""``raw-frame/1``: the framed column values that are a SQL record's original bytes."""

from __future__ import annotations

import pytest
from hypothesis import given, settings
from hypothesis import strategies as st

from ledgerproof.ingestion.decode.frames import (
    MAX_CHUNK_BYTES,
    MAX_FRAME_BYTES,
    MISSING,
    Column,
    Frame,
    RecordSpan,
    check_tiling,
    encode_frame,
    iter_frames,
    native_key,
    split_records,
)
from ledgerproof.ingestion.errors import IngestError, ReasonCode

COLUMNS: tuple[Column, ...] = (b"E-1", None, b"", MISSING)
# u32 body length, u16 column count, then one tagged entry per column.
FRAME = b"\x00\x00\x00\x11\x00\x04\x01\x00\x00\x00\x03E-1\x00\x01\x00\x00\x00\x00\x02"


def framed(body: bytes) -> bytes:
    return len(body).to_bytes(4, "big") + body


def refused(data: bytes) -> ReasonCode:
    with pytest.raises(IngestError) as caught:
        list(iter_frames(data))
    return caught.value.code


def test_the_bytes_of_a_frame_are_fixed() -> None:
    assert encode_frame(COLUMNS) == FRAME
    assert list(iter_frames(FRAME)) == [Frame(0, len(FRAME), COLUMNS)]


def test_frames_follow_each_other() -> None:
    first, second = encode_frame([b"a"]), encode_frame([])
    assert list(iter_frames(first + second)) == [
        Frame(0, len(first), (b"a",)),
        Frame(len(first), len(second), ()),
    ]
    assert list(iter_frames(b"")) == []


@pytest.mark.parametrize(
    "data",
    [
        pytest.param(b"\x00\x00\x00", id="short length"),
        pytest.param(framed(b"\x00"), id="body without a count"),
        pytest.param(FRAME[:-1], id="body runs past the chunk"),
        pytest.param(framed(b"\x00\x01"), id="fewer entries than counted"),
        pytest.param(framed(b"\x00\x00\x00"), id="trailing byte"),
        pytest.param(framed(b"\x00\x01\x03"), id="unknown tag"),
        pytest.param(framed(b"\x00\x01\x01\x00\x00"), id="short value length"),
        pytest.param(framed(b"\x00\x01\x01\x00\x00\x00\x02a"), id="value runs past the body"),
    ],
)
def test_malformed_records_are_refused(data: bytes) -> None:
    assert refused(data) is ReasonCode.FRAME_MALFORMED


def test_frames_before_a_malformed_one_are_still_yielded() -> None:
    frames = iter_frames(FRAME + b"\xff")
    assert next(frames).columns == COLUMNS
    with pytest.raises(IngestError):
        next(frames)


def test_record_and_chunk_bounds() -> None:
    # 4 length, 2 count, 1 tag and 4 value length bytes surround the value.
    largest = bytes(MAX_FRAME_BYTES - 11)
    frame = encode_frame([largest])
    assert len(frame) == MAX_FRAME_BYTES
    assert [f.length for f in iter_frames(frame)] == [MAX_FRAME_BYTES]
    with pytest.raises(IngestError) as caught:
        encode_frame([largest + b"x"])
    assert caught.value.code is ReasonCode.FRAME_MALFORMED
    with pytest.raises(IngestError):  # refused before it is copied into a frame
        encode_frame([bytes(MAX_FRAME_BYTES + 1)])
    too_long = framed((1).to_bytes(2, "big") + b"\x01" + (len(largest) + 1).to_bytes(4, "big"))
    body = bytearray(frame[4:] + b"x")
    body[3:7] = (len(largest) + 1).to_bytes(4, "big")
    assert refused(framed(bytes(body))) is ReasonCode.FRAME_MALFORMED
    assert refused(too_long) is ReasonCode.FRAME_MALFORMED
    assert refused(bytes(MAX_CHUNK_BYTES + 1)) is ReasonCode.FRAME_MALFORMED


def test_column_count_is_bounded() -> None:
    assert len(encode_frame([None] * 65535)) == 4 + 2 + 65535
    with pytest.raises(IngestError) as caught:
        encode_frame([None] * 65536)
    assert caught.value.code is ReasonCode.FRAME_MALFORMED


def test_native_key_is_the_key_entries_in_contract_order() -> None:
    [frame] = iter_frames(FRAME)
    assert native_key(frame, (0,)) == b"\x01\x00\x00\x00\x03E-1"
    assert native_key(frame, (1, 0)) == b"\x00\x01\x00\x00\x00\x03E-1"
    assert native_key(frame, (2, 3)) == b"\x01\x00\x00\x00\x00\x02"


def test_split_records_covers_every_byte() -> None:
    good, short = encode_frame([b"k", b"v"]), encode_frame([b"k"])
    chunk = good + short + b"\x00\x01"
    spans = [span for span, _ in split_records(chunk, column_count=2, key_positions=(0,))]
    assert spans == [
        RecordSpan(0, len(good), b"\x01\x00\x00\x00\x01k"),
        RecordSpan(len(good), len(short), b""),  # wrong column count: no key
        RecordSpan(len(good) + len(short), 2, b""),  # malformed: the rest of the chunk
    ]
    check_tiling(spans, len(chunk))
    assert [frame is None for _, frame in split_records(chunk, 2, (0,))] == [False, False, True]


def spans(*pairs: tuple[int, int]) -> list[RecordSpan]:
    return [RecordSpan(offset, length, b"") for offset, length in pairs]


@pytest.mark.parametrize(
    ("pairs", "length"),
    [
        pytest.param([(1, 4)], 5, id="does not start at 0"),
        pytest.param([(0, 2), (3, 2)], 5, id="gap"),
        pytest.param([(0, 3), (2, 3)], 5, id="overlap"),
        pytest.param([(0, 4)], 5, id="short"),
        pytest.param([(0, 6)], 5, id="long"),
        pytest.param([(0, 5), (5, 0)], 5, id="empty span"),
        pytest.param([(3, 2), (0, 3)], 5, id="out of order"),
        pytest.param([], 1, id="no spans"),
        pytest.param([(0, 1)], 0, id="span over an empty chunk"),
    ],
)
def test_bad_tiling_is_refused(pairs: list[tuple[int, int]], length: int) -> None:
    with pytest.raises(IngestError) as caught:
        check_tiling(spans(*pairs), length)
    assert caught.value.code is ReasonCode.SPANS_DO_NOT_TILE


def test_good_tiling() -> None:
    check_tiling([], 0)
    check_tiling(spans((0, 3), (3, 2)), 5)


@settings(max_examples=300, deadline=None)
@given(st.binary(max_size=4096))
def test_iter_frames_never_raises_unexpected(data: bytes) -> None:
    try:
        list(iter_frames(data))
    except IngestError:
        assert refused(data) is ReasonCode.FRAME_MALFORMED
    check_tiling([span for span, _ in split_records(data, 2, (0,))], len(data))


@settings(max_examples=100, deadline=None)
@given(
    st.lists(
        st.lists(st.one_of(st.none(), st.just(MISSING), st.binary(max_size=20)), max_size=5),
        max_size=5,
    )
)
def test_encode_then_decode_is_identity(records: list[list[Column]]) -> None:
    data = b"".join(encode_frame(record) for record in records)
    assert [list(frame.columns) for frame in iter_frames(data)] == records
