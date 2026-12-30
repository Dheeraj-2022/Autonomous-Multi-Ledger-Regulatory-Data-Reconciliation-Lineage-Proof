//! `raw-frame/1` (ADR-0009), as `decode/frames.py` reads it. The input is hostile.

pub const MAX_FRAME_BYTES: usize = 16 * 1024 * 1024;
pub const MAX_CHUNK_BYTES: usize = 64 * 1024 * 1024;
const LENGTH: usize = 4;
const COUNT: usize = 2;
const NULL: u8 = 0;
const VALUE: u8 = 1;
const MISSING: u8 = 2;

/// One column of a frame: a value's bytes (a range of the chunk), null, or missing.
#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub enum Column {
    Null,
    Missing,
    Value { start: usize, end: usize },
}

/// The bytes of one record, or of a chunk's unreadable remainder, and its native key.
pub struct Span {
    pub offset: usize,
    pub length: usize,
    pub key: Vec<u8>,
}

/// One record: its span, and its columns if it could be framed.
pub struct Record {
    pub span: Span,
    pub columns: Option<Vec<Column>>,
}

struct Malformed;

fn take(start: usize, size: usize, limit: usize) -> Result<(usize, usize), Malformed> {
    if size > limit.saturating_sub(start) {
        return Err(Malformed);
    }
    Ok((start, start + size))
}

fn be(data: &[u8], start: usize, end: usize) -> usize {
    data[start..end]
        .iter()
        .fold(0usize, |acc, byte| (acc << 8) | usize::from(*byte))
}

/// The entries of one body (`chunk[start..end]`), which they must fill exactly.
fn columns(chunk: &[u8], start: usize, end: usize) -> Result<Vec<Column>, Malformed> {
    let (a, b) = take(start, COUNT, end)?;
    let count = be(chunk, a, b);
    let mut position = b;
    let mut found = Vec::new();
    for _ in 0..count {
        let (a, b) = take(position, 1, end)?;
        let tag = chunk[a];
        position = b;
        match tag {
            NULL => found.push(Column::Null),
            MISSING => found.push(Column::Missing),
            VALUE => {
                let (a, b) = take(position, LENGTH, end)?;
                let size = be(chunk, a, b);
                position = b;
                let (a, b) = take(position, size, end)?;
                found.push(Column::Value { start: a, end: b });
                position = b;
            }
            _ => return Err(Malformed),
        }
    }
    if position != end {
        return Err(Malformed);
    }
    Ok(found)
}

fn entry(chunk: &[u8], column: Column, out: &mut Vec<u8>) {
    match column {
        Column::Null => out.push(NULL),
        Column::Missing => out.push(MISSING),
        Column::Value { start, end } => {
            out.push(VALUE);
            out.extend_from_slice(&u32::try_from(end - start).unwrap_or(u32::MAX).to_be_bytes());
            out.extend_from_slice(&chunk[start..end]);
        }
    }
}

/// Every byte of a chunk as records: one per frame, then any unreadable remainder, which has
/// neither a key nor columns. A frame with the wrong column count has no native key.
pub fn split_records(chunk: &[u8], column_count: usize, key_positions: &[usize]) -> Vec<Record> {
    let mut records = Vec::new();
    let mut offset = 0;
    while offset < chunk.len() {
        let framed = take(offset, LENGTH, chunk.len()).and_then(|(a, b)| {
            let size = be(chunk, a, b);
            if LENGTH + size > MAX_FRAME_BYTES {
                return Err(Malformed);
            }
            let (start, end) = take(b, size, chunk.len())?;
            Ok((size, columns(chunk, start, end)?))
        });
        let Ok((size, found)) = framed else {
            records.push(Record {
                span: Span {
                    offset,
                    length: chunk.len() - offset,
                    key: Vec::new(),
                },
                columns: None,
            });
            return records;
        };
        let mut key = Vec::new();
        if found.len() == column_count {
            for &position in key_positions {
                entry(chunk, found[position], &mut key);
            }
        }
        records.push(Record {
            span: Span {
                offset,
                length: LENGTH + size,
                key,
            },
            columns: Some(found),
        });
        offset += LENGTH + size;
    }
    records
}
