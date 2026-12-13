"""Deterministic chaos generator: three ledgers with labelled breaks, evidence and a manifest.

Determinism comes from named RNG streams (``rng.derive_rng``), integer-only draws and
Decimal-only money (``fees``). Nothing here reads the wall clock.
"""
