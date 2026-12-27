"""The connector interface, the isolated host that runs one, and its conformance checks.

No module here imports a source driver: the drivers live in ``ingestion.connectors``, which the
host loads by name inside the child process.
"""
