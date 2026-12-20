"""Request-scoped access to the app's ``SandboxStore``."""

from __future__ import annotations

from fastapi import Request

from ledgerproof.api.store import SandboxStore


def get_store(request: Request) -> SandboxStore:
    store = request.app.state.store
    assert isinstance(store, SandboxStore)  # noqa: S101 (set once by create_app)
    return store
