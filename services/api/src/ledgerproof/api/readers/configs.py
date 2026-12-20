"""Committed business-rule configs: identity (config_id, version) and content hash."""

from __future__ import annotations

from typing import Final

import yaml

from ledgerproof.api.errors import ArtifactMalformedError
from ledgerproof.api.models.status import ConfigFile
from ledgerproof.api.readers.files import ReadFile

CONFIGS: Final[tuple[tuple[str, str], ...]] = (
    ("config/generator/default.v1.yaml", "config/schemas/generator.v1.schema.json"),
    ("config/recon/tolerances.v1.yaml", "config/schemas/tolerances.v1.schema.json"),
    ("config/policy/golden_labeling.v1.yaml", "config/schemas/golden_labeling.v1.schema.json"),
    ("config/policy/materiality.v1.yaml", "config/schemas/materiality.v1.schema.json"),
)


def config_file(read: ReadFile, schema_path: str | None) -> ConfigFile:
    text = read.text()
    try:
        doc: object = yaml.safe_load(text)
    except yaml.YAMLError as exc:
        msg = f"{read.source.path} is not valid YAML"
        raise ArtifactMalformedError(msg, str(exc)) from exc
    config_id = doc.get("config_id") if isinstance(doc, dict) else None
    version = doc.get("version") if isinstance(doc, dict) else None
    if not isinstance(config_id, str) or not isinstance(version, int) or isinstance(version, bool):
        msg = f"{read.source.path} has no string config_id and integer version"
        raise ArtifactMalformedError(msg)
    return ConfigFile(
        path=read.source.path,
        config_id=config_id,
        version=version,
        sha256=read.source.sha256,
        schema_path=schema_path,
        text=text,
    )
