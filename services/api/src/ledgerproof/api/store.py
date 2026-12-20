"""``SandboxStore``: composes the pure readers over one ``ApiSettings``.

Every method reads from disk on each call except the parsed run manifests, which are cached
per run and keyed on the run record's sha256 (a regenerated dataset is re-read). Nothing is
cached across process restarts.
"""

from __future__ import annotations

from pathlib import Path

from ledgerproof.api.errors import (
    ArtifactMalformedError,
    ArtifactUnavailableError,
    NotFoundError,
)
from ledgerproof.api.models.common import SourceRef
from ledgerproof.api.models.runs import RunListItem, RunRecord
from ledgerproof.api.models.status import (
    ConfigFile,
    GateReport,
    LocalGateLog,
    StatusReport,
)
from ledgerproof.api.readers import configs, gate_log, golden, runs
from ledgerproof.api.readers.files import ReadFile, read_file
from ledgerproof.api.readers.golden import GoldenSet
from ledgerproof.api.readers.paths import RUN_ID, check_id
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

    # ------------------------------------------------------------ local dataset runs

    def golden_source_dataset_sha256(self) -> str:
        loaded, _ = self.golden()
        return loaded.source_run.run.dataset_sha256

    def run_dir(self, run_id: str) -> Path:
        check_id("run_id", run_id, RUN_ID)
        path = self.settings.chaos_root / run_id
        if path.is_symlink() or path.is_junction():
            msg = f"out/chaos/{run_id} is a link; links are never followed"
            raise ArtifactMalformedError(msg)
        if not path.is_dir():
            msg = f"no dataset run {run_id!r} under out/chaos/"
            raise NotFoundError(msg, runs.CREATE_COMMAND)
        return path

    def run_record(self, run_id: str) -> tuple[RunRecord, ReadFile]:
        root = self.run_dir(run_id)
        try:
            read = read_file(self.repo, root, "run.json", "local-artifact")
        except ArtifactUnavailableError as exc:
            msg = f"out/chaos/{run_id}/run.json is absent: generation did not finish"
            raise ArtifactUnavailableError(msg, runs.CREATE_COMMAND) from exc
        return runs.parse_record(read), read

    def run_file(self, run_id: str, record: RunRecord, rel: str) -> ReadFile:
        """A run file whose bytes are checked against the sha256 in run.json first."""
        read = read_file(self.repo, self.run_dir(run_id), rel, "local-artifact")
        return runs.check_recorded(read, rel, record)

    def list_runs(self) -> tuple[bool, tuple[RunListItem, ...], tuple[SourceRef, ...]]:
        chaos = self.settings.chaos_root
        if not chaos.is_dir():
            return False, (), ()
        golden_sha = self.golden_source_dataset_sha256()
        items: list[RunListItem] = []
        sources: list[SourceRef] = []
        for child in sorted(chaos.iterdir()):
            if not child.is_dir() or RUN_ID.fullmatch(child.name) is None:
                continue
            try:
                record, read = self.run_record(child.name)
            except ArtifactUnavailableError as exc:
                items.append(_item(child.name, "incomplete", exc.message))
            except ArtifactMalformedError as exc:
                items.append(_item(child.name, "malformed", exc.message))
            else:
                sources.append(read.source)
                identity = record.model_dump(exclude={"files"})
                items.append(
                    RunListItem(
                        run_id=child.name,
                        state="complete",
                        problem=None,
                        identity=identity,  # type: ignore[arg-type]  # validated below
                        is_golden_source=record.dataset_sha256 == golden_sha,
                    )
                )
        return True, tuple(items), tuple(sources)


def _item(run_id: str, state: str, problem: str) -> RunListItem:
    return RunListItem.model_validate(
        {
            "run_id": run_id,
            "state": state,
            "problem": problem,
            "identity": None,
            "is_golden_source": False,
        }
    )
