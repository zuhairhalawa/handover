"""Settings read from the environment (.env is loaded if present)."""
from __future__ import annotations

import os
from dataclasses import dataclass, field
from pathlib import Path
from typing import Literal, Mapping
from urllib.parse import urlparse

from dotenv import load_dotenv

from handover import paths

CLOUD_HOST = "mcp.mekodata.ai"


@dataclass(frozen=True)
class Settings:
    meko_url: str
    meko_token: str | None
    meko_billing_token: str | None
    meko_target: Literal["local", "cloud"]
    model_backend: Literal["local", "claude"]
    local_model_url: str
    local_model_name: str
    claude_effort: str = "medium"
    runs_dir: Path = field(default_factory=paths.runs_dir)  # <project root>/runs, whatever the current folder

    @classmethod
    def from_env(cls, env: Mapping[str, str] | None = None) -> "Settings":
        if env is None:
            load_dotenv(paths.project_root() / ".env")
            env = os.environ
        url = env.get("MEKO_URL") or "http://127.0.0.1:7777/mcp"
        host = urlparse(url).hostname
        backend = env.get("MODEL_BACKEND") or "local"
        if backend not in ("local", "claude"):
            raise ValueError(f"MODEL_BACKEND must be 'local' or 'claude', got {backend!r}")
        return cls(
            meko_url=url,
            meko_token=env.get("MEKO_TOKEN") or None,
            meko_billing_token=env.get("MEKO_BILLING_TOKEN") or None,
            meko_target="cloud" if host == CLOUD_HOST else "local",
            model_backend=backend,
            local_model_url=env.get("LOCAL_MODEL_URL") or "http://localhost:1234/v1",
            local_model_name=env.get("LOCAL_MODEL_NAME") or "local-model",
            claude_effort=env.get("CLAUDE_EFFORT") or "medium",
        )
