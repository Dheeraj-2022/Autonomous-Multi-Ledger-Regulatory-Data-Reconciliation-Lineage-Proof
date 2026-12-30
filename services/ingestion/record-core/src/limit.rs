//! The memory limit the child holds itself to, as `decode/worker.py` does.
//!
//! On Linux it is the OS's (`RLIMIT_AS`, address space). On Windows the worker sets a job
//! object's committed-memory limit; no vetted safe wrapper can set that flag (`win32job` 2.1.0
//! only offers the working set) and this crate forbids `unsafe`. So on Windows the child keeps
//! its own account instead: every allocation it makes is bounded by the request, and `admits`
//! refuses up front a request whose worst case exceeds the limit (Task 12 ruling R75; a gap that
//! blocks adoption, not a parity difference on any request within the limit).

/// Room for the request header (1 MiB), the stack and the runtime.
const SLACK_BYTES: usize = 16 * 1024 * 1024;
/// The most the child holds per chunk byte: the chunk, its records (a 6-byte frame costs about
/// 80 bytes of bookkeeping), the decoded columns, the Arrow stream and the reply, all at once.
const BYTES_PER_CHUNK_BYTE: usize = 24;

/// Whether a request with this chunk length fits the limit by the child's own account.
pub fn admits(max_bytes: usize, chunk_length: usize) -> bool {
    chunk_length
        .checked_mul(BYTES_PER_CHUNK_BYTE)
        .and_then(|bytes| bytes.checked_add(SLACK_BYTES))
        .is_some_and(|bytes| bytes <= max_bytes)
}

#[cfg(windows)]
pub fn apply(max_bytes: usize) -> bool {
    // The account above is the limit; it cannot be refused, only exceeded by a request.
    max_bytes > 0
}

#[cfg(unix)]
pub fn apply(max_bytes: usize) -> bool {
    let bytes = max_bytes as u64;
    rlimit::setrlimit(rlimit::Resource::AS, bytes, bytes).is_ok()
}
