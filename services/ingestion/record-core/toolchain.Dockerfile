# The Task 12 toolchain (ADR-0008, P4): Rust 1.100.1 pinned by digest, plus what the record
# core's checks need. Nothing is installed on Windows; the Windows binary is cross-built here.
#   docker build -t ledgerproof-rust-toolchain:1 -f toolchain.Dockerfile .
FROM rust:1.100.1@sha256:d8efef4176c256ac3b3a94cb964ce570e37906df5a818b4e8a0993a886b5932f

# MinGW links the x86_64-pc-windows-gnu binary that the Windows parity test and benchmark run.
RUN apt-get update \
    && apt-get install -y --no-install-recommends gcc-mingw-w64-x86-64 \
    && rm -rf /var/lib/apt/lists/*
RUN rustup component add clippy rustfmt \
    && rustup target add x86_64-pc-windows-gnu
RUN cargo install --locked cargo-audit@0.23.0 cargo-deny@0.22.3 \
    && rm -rf /usr/local/cargo/registry
