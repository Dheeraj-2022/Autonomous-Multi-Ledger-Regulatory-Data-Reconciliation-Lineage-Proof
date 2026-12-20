"""Service health and capability disclosure."""

from __future__ import annotations

from typing import Literal

from ledgerproof.api.models.common import Frozen, Meta


class Health(Frozen):
    status: Literal["ok"]
    service: Literal["ledgerproof-api"]
    api_version: Literal["v1"]
    layer: Literal["L00"]


class HealthResponse(Frozen):
    meta: Meta
    data: Health


class Capability(Frozen):
    id: str
    name: str
    available: bool
    description: str
    owning_layer: str | None = None


class Capabilities(Frozen):
    read_only: Literal[True]
    disclosure: str
    available: tuple[Capability, ...]
    unavailable: tuple[Capability, ...]


class CapabilitiesResponse(Frozen):
    meta: Meta
    data: Capabilities
