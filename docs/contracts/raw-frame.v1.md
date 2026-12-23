# `raw-frame/1`: the original bytes of a SQL record

SQL drivers do not expose wire bytes, so the original bytes of a record are its column values
exactly as the driver returned them, framed before any decoding
([ADR-0009](../adr/0009-l01-proof-format.md)). A record's commitment covers these bytes, so any
change to them needs a `/2`. Implementation: `ledgerproof.ingestion.decode.frames`.

## Layout

All integers are unsigned and big-endian.

| Part | Bytes |
|---|---|
| Record | `u32 body_length`, then the body |
| Body | `u16 column_count`, then exactly `column_count` entries |
| Null entry | `0x00` |
| Value entry | `0x01`, `u32 length`, then `length` bytes |
| Missing entry | `0x02` |

A chunk is zero or more records, one after another, with nothing between them. Columns are in the
field order of the source contract. Null, an empty value, the text `0` and a missing column are
four different entries.

Example, the columns `"E-1"`, null, empty, missing:

```
00000011 0004 01 00000003 452d31 00 01 00000000 02
```

## Bounds

- One record, its length prefix included: at most 16 MiB (`16 * 1024 * 1024` bytes).
- One chunk: at most 64 MiB.
- At most 65535 columns.

## Malformed input

The entries must fill the body exactly. A record is malformed if it is short, has trailing bytes,
has an unknown tag, holds fewer entries than its count, has a length that runs past the body or
the chunk, or exceeds a bound. There is no way to find the next record after a malformed one, so
the rest of the chunk from that record on is kept as one rejected span (`FRAME_MALFORMED`) with an
empty native key. Earlier records stand.

## Native key

The entries of the key columns (tag, and for a value its length and bytes), concatenated in the
contract's key order, without the body length or column count. A null key column contributes
`0x00`. A record whose column count differs from the contract has an empty native key.

## Spans

Each record, and any malformed remainder, is a span `(offset, length, native_key)`. The spans of
a chunk, in order, start at 0, each starts where the one before ends, none is empty, and the last
ends at the chunk's length. An empty chunk has no spans. A rejected record keeps its span, so its
bytes are committed like any other.
