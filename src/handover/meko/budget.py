"""Lifetime call budget for Meko Cloud free-plan limits (persisted to a JSON file)."""
from __future__ import annotations

import json
import os
import threading
from pathlib import Path

CLOUD_LIMITS: dict[str, int] = {
    "datapacks": 8,
    "conversation_turns": 800,
    "memory_adds": 8000,
    "memory_searches": 800,
    "knowledge_searches": 800,
    "context_searches": 800,
    # The plan page says "Add conversations 1,000"; unknown whether that counts conversations
    # or messages, so both categories (this and conversation_turns) are counted.
    "conversations": 800,
}

TOOL_CATEGORY: dict[str, str] = {
    "datapack_create": "datapacks",
    "conversation_create": "conversations",
    "conversation_add_message": "conversation_turns",
    "memory_add": "memory_adds",
    "memory_search": "memory_searches",
    "knowledgebase_search": "knowledge_searches",
    "context_search": "context_searches",
    "selflearning_verify": "context_searches",
}


class BudgetExceeded(Exception):
    def __init__(self, category: str, limit: int):
        super().__init__(f"Meko Cloud budget exhausted for {category} (limit {limit})")
        self.category = category
        self.limit = limit


class BudgetStateError(Exception):
    def __init__(self, path: Path, detail: str):
        super().__init__(f"Unreadable budget state file {path}: {detail}")
        self.path = Path(path)
        self.detail = detail


class CallBudget:
    def __init__(self, limits: dict[str, int], state_path: Path):
        self.limits = dict(limits)
        self.state_path = Path(state_path)
        self._lock = threading.Lock()
        self._used: dict[str, int] = self._load()

    def _load(self) -> dict[str, int]:
        try:
            text = self.state_path.read_text()
        except FileNotFoundError:
            return {}
        except (OSError, UnicodeDecodeError) as e:
            raise BudgetStateError(self.state_path, str(e)) from e
        try:
            data = json.loads(text)
        except json.JSONDecodeError as e:
            raise BudgetStateError(self.state_path, f"invalid JSON ({e})") from e
        if not isinstance(data, dict):
            raise BudgetStateError(self.state_path, "expected a JSON object")
        for k, v in data.items():
            if not isinstance(v, int) or isinstance(v, bool) or v < 0:
                raise BudgetStateError(self.state_path, f"bad count for {k!r}: {v!r}")
        return dict(data)

    def _save(self) -> None:
        self.state_path.parent.mkdir(parents=True, exist_ok=True)
        tmp = self.state_path.with_suffix(self.state_path.suffix + ".tmp")
        tmp.write_text(json.dumps(self._used, indent=2, sort_keys=True))
        os.replace(tmp, self.state_path)

    def check_and_count(self, tool: str) -> None:
        category = TOOL_CATEGORY.get(tool)
        if category is None:
            return
        with self._lock:
            limit = self.limits.get(category)
            used = self._used.get(category, 0)
            if limit is not None and used >= limit:
                raise BudgetExceeded(category, limit)
            self._used[category] = used + 1
            self._save()

    def usage(self) -> dict[str, int]:
        with self._lock:
            return dict(self._used)
