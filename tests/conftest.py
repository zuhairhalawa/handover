"""Every test gets its own project root (tmp_path), so no test touches the real runs/, research/ or
.meko_usage.json."""
from __future__ import annotations

import pytest


@pytest.fixture(autouse=True)
def _project_root(tmp_path, monkeypatch):
    monkeypatch.setenv("HANDOVER_ROOT", str(tmp_path))
