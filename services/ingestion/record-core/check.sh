#!/bin/sh
# Every check ADR-0008 asks of the record core, then the Windows binary. Runs only inside the
# toolchain container (toolchain.Dockerfile), with this directory mounted at /src:
#   docker run --rm -v "<this dir>:/src" -v ledgerproof-cargo-registry:/usr/local/cargo/registry \
#     -w /src ledgerproof-rust-toolchain:1 sh check.sh
set -eu
[ -f Cargo.lock ] || cargo generate-lockfile
echo "== fmt";            cargo fmt --check
echo "== clippy linux";   cargo clippy --locked --all-targets
echo "== clippy windows"; cargo clippy --locked --all-targets --target x86_64-pc-windows-gnu
echo "== test";           cargo test --locked
echo "== audit";          cargo audit --deny warnings
echo "== deny";           cargo deny --locked check
echo "== build windows";  cargo build --locked --release --target x86_64-pc-windows-gnu
ls -l target/x86_64-pc-windows-gnu/release/lpi-record-core.exe
echo "== all checks passed"
