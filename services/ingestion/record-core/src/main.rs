//! `lpi-record-core`: the decoder child in Rust, with `decode/worker.py`'s protocol and exit
//! codes. One request on stdin, one reply on stdout, then exit. It gets no key and no
//! environment, and limits its own memory before it reads anything.

mod arrow;
mod contract;
mod decode;
mod frames;
mod limit;

use std::io::{Read, Write};
use std::process::ExitCode;

const EXIT_NO_LIMIT: u8 = 70;
const EXIT_MEMORY: u8 = 71;
const EXIT_BAD_REQUEST: u8 = 72;
const MAX_REQUEST_HEADER_BYTES: usize = 1024 * 1024;

enum Failure {
    BadRequest,
    Memory,
}

/// `--max-rss-bytes N` with N decimal digits; 0 means no limit, which is refused.
fn limit_from(args: &[String]) -> Option<usize> {
    match args {
        [flag, text]
            if flag == "--max-rss-bytes"
                && !text.is_empty()
                && text.bytes().all(|b| b.is_ascii_digit()) =>
        {
            text.parse::<usize>().ok().filter(|n| *n > 0)
        }
        _ => None,
    }
}

fn read_message(
    input: &mut impl Read,
    max_bytes: usize,
    admits: impl Fn(usize) -> bool,
) -> Result<Vec<u8>, Failure> {
    let mut length = [0u8; 4];
    input
        .read_exact(&mut length)
        .map_err(|_| Failure::BadRequest)?;
    let size = u32::from_be_bytes(length) as usize;
    if size > max_bytes {
        return Err(Failure::BadRequest);
    }
    if !admits(size) {
        return Err(Failure::Memory);
    }
    let mut message = Vec::new();
    message
        .try_reserve_exact(size)
        .map_err(|_| Failure::Memory)?;
    input
        .take(size as u64)
        .read_to_end(&mut message)
        .map_err(|_| Failure::BadRequest)?;
    if message.len() != size {
        return Err(Failure::BadRequest);
    }
    Ok(message)
}

fn write_message(out: &mut Vec<u8>, payload: &[u8]) {
    out.extend_from_slice(&(payload.len() as u32).to_be_bytes());
    out.extend_from_slice(payload);
}

fn reply(input: &mut impl Read, max_bytes: usize) -> Result<Vec<u8>, Failure> {
    let header = read_message(input, MAX_REQUEST_HEADER_BYTES, |_| true)?;
    let contract = contract::parse_header(&header).map_err(|_| Failure::BadRequest)?;
    // Everything the child holds is bounded by the chunk: a chunk too large for the limit is
    // the worker's EXIT_MEMORY, refused before any of it is allocated.
    let chunk = read_message(input, frames::MAX_CHUNK_BYTES, |size| {
        limit::admits(max_bytes, size)
    })?;
    let records = frames::split_records(&chunk, contract.fields.len(), &contract.key_positions);
    let (rows, rejects) = decode::decode(&chunk, &records, &contract);

    let mut spans = Vec::new();
    for record in &records {
        let span = &record.span;
        spans.extend_from_slice(&(span.offset as u64).to_be_bytes());
        spans.extend_from_slice(&(span.length as u64).to_be_bytes());
        spans.extend_from_slice(&(span.key.len() as u32).to_be_bytes());
        spans.extend_from_slice(&span.key);
    }
    let mut refused = Vec::new();
    for reject in &rejects {
        refused.extend_from_slice(&reject.index.to_be_bytes());
        refused.push(reject.code as u8);
        refused.extend_from_slice(&reject.field.to_be_bytes());
    }
    let mut out = Vec::new();
    write_message(&mut out, &spans);
    write_message(&mut out, &refused);
    write_message(&mut out, &arrow::ipc_stream(&rows));
    Ok(out)
}

fn main() -> ExitCode {
    let args: Vec<String> = std::env::args().skip(1).collect();
    let Some(max_bytes) = limit_from(&args) else {
        return ExitCode::from(EXIT_NO_LIMIT);
    };
    if !limit::apply(max_bytes) {
        return ExitCode::from(EXIT_NO_LIMIT);
    }
    let out = match reply(&mut std::io::stdin().lock(), max_bytes) {
        Ok(out) => out,
        Err(Failure::BadRequest) => return ExitCode::from(EXIT_BAD_REQUEST),
        Err(Failure::Memory) => return ExitCode::from(EXIT_MEMORY),
    };
    let mut stdout = std::io::stdout().lock();
    if stdout
        .write_all(&out)
        .and_then(|()| stdout.flush())
        .is_err()
    {
        return ExitCode::FAILURE;
    }
    ExitCode::SUCCESS
}
