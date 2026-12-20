"""``SandboxStore``: composes the pure readers over one ``ApiSettings``.

Every method reads from disk on each call except the parsed run manifests, which are cached
per run and keyed on the run record's sha256 (a regenerated dataset is re-read). Nothing is
cached across process restarts.
"""

from __future__ import annotations

from ledgerproof.api.errors import ArtifactUnavailableError
from ledgerproof.api.models.common import SourceRef
from ledgerproof.api.models.status import (
    ConfigFile,
    GateReport,
    LocalGateLog,
    StatusReport,
)
from ledgerproof.api.readers import configs, gate_log, golden
from ledgerproof.api.readers.files import read_file
from ledgerproof.api.readers.golden import GoldenSet
from ledgerproof.api.readers.status_md import parse_status
from ledgerproof.api.settings import ApiSettings


class SandboxStore:
    def __init__(self, settings: ApiSettings) -> None:
        self.settings = settings
        self.repo = settings.repo_root

    # ------------------------------------------------------------ repository documents

    def status(self) -> tuple[StatusReport, SourceRef]:
        read = read_file(self.repo, self.repo, "docs/STATUS.md", "repository")
        return parse_status(read.text()), read.source

    def configs(self) -> tuple[tuple[ConfigFile, ...], tuple[SourceRef, ...]]:
        files: list[ConfigFile] = []
        sources: list[SourceRef] = []
        for rel, schema in configs.CONFIGS:
            read = read_file(self.repo, self.repo, rel, "repository")
            files.append(configs.config_file(read, schema))
            sources.append(read.source)
        return tuple(files), tuple(sources)

    # ------------------------------------------------------------ local gate artifacts

    def local_gate_log(self) -> tuple[LocalGateLog, tuple[SourceRef, ...]]:
        status, status_source = self.status()
        gates = self.settings.gates_root
        sources: list[SourceRef] = []
        log_text: str | None = None
        report: GateReport | None = None
        report_present = False
        try:
            log = read_file(self.repo, gates, "L00-gate.log", "local-artifact")
        except ArtifactUnavailableError:
            pass
        else:
            log_text = log.data.decode("utf-8", errors="replace")
            sources.append(log.source)
        try:
            raw = read_file(self.repo, gates, "L00-report.json", "local-artifact")
        except ArtifactUnavailableError:
            pass
        else:
            report_present = True
            report = gate_log.parse_report(raw.json())
            sources.append(raw.source)
        sources.append(status_source)
        return gate_log.build(log_text, report, report_present, status), tuple(sources)

    # ------------------------------------------------------------ golden set v1

    def golden(self) -> tuple[GoldenSet, tuple[SourceRef, ...]]:
        base = self.repo / golden.GOLDEN_DIR
        jsonl = read_file(self.repo, base, "golden.jsonl", "repository")
        schema = read_file(self.repo, base, "golden.schema.json", "repository")
        source_run = read_file(self.repo, base, "source_run.json", "repository")
        loaded = golden.load(jsonl, schema, source_run)
        return loaded, (jsonl.source, schema.source, source_run.source)

    def committed_sha256(self, rel: str) -> str | None:
        """sha256 of a committed file now, or None if it is absent."""
        try:
            return read_file(self.repo, self.repo, rel, "repository").source.sha256
        except ArtifactUnavailableError:
            return None
