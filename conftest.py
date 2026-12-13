"""Repo-wide pytest configuration: Hypothesis profiles.

Select with HYPOTHESIS_PROFILE=dev|ci (default: dev). No deadlines: Windows and shared CI
runners have noisy timing, and a deadline flake is a skipped signal, not a finding.
"""

from __future__ import annotations

import os

from hypothesis import HealthCheck, settings

settings.register_profile("dev", max_examples=200, deadline=None)
settings.register_profile(
    "ci",
    max_examples=1000,
    deadline=None,
    print_blob=True,
    suppress_health_check=[HealthCheck.too_slow],
)
settings.load_profile(os.environ.get("HYPOTHESIS_PROFILE", "dev"))
