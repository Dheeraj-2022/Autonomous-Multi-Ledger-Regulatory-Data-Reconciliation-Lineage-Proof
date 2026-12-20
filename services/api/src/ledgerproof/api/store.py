"""``SandboxStore``: composes the pure readers over one ``ApiSettings``.

Parsed manifests are cached per run, keyed on the run record's sha256, so a regenerated
dataset is re-read and nothing survives a process restart.
"""

from __future__ import annotations

from ledgerproof.api.settings import ApiSettings


class SandboxStore:
    def __init__(self, settings: ApiSettings) -> None:
        self.settings = settings
