"""Remove account identifiers and e-mail addresses from text that may reach logs, reports or bundles."""
from __future__ import annotations

import re

_ACCOUNT = re.compile(r"(account\s+)[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{12}",
                      re.IGNORECASE)
_EMAIL = re.compile(r"[\w.+-]+@[\w-]+(?:\.[\w-]+)+")

# Meko's personal fields: dropped from rows and bundles, never printed.
PERSONAL_FIELDS = frozenset({"user_id", "user_name", "user_email", "user_email_id", "owner_name", "owner_email",
                             "datapack_owner_name", "datapack_owner_email_id"})


def redact(text: str) -> str:
    return _EMAIL.sub("<account>", _ACCOUNT.sub(r"\1<account>", str(text)))
