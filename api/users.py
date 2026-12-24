"""Directory of known users: display names and roles, for the workbench UI.

Loaded from JSON of the form
``{"auditor-1": {"display_name": "Dana R.", "roles": ["auditor"]}}``.
"""

from __future__ import annotations

import json
from dataclasses import dataclass


@dataclass(frozen=True)
class UserInfo:
    user_id: str
    display_name: str
    roles: frozenset[str]


class UserDirectory:
    def __init__(self, users: dict[str, UserInfo]) -> None:
        self._users = dict(users)

    @classmethod
    def from_json(cls, raw: str) -> UserDirectory:
        try:
            data = json.loads(raw)
        except json.JSONDecodeError as exc:
            raise ValueError(f"user directory is not valid JSON: {exc}") from exc
        if not isinstance(data, dict):
            raise ValueError("user directory must be a JSON object keyed by user id")  # noqa: TRY004
        users: dict[str, UserInfo] = {}
        for user_id, entry in data.items():
            if not isinstance(entry, dict):
                raise ValueError(f"user {user_id!r}: expected an object")  # noqa: TRY004
            name, roles = entry.get("display_name"), entry.get("roles")
            if not isinstance(name, str) or not name:
                raise ValueError(f"user {user_id!r}: display_name must be a non-empty string")
            if not isinstance(roles, list) or not all(isinstance(r, str) for r in roles):
                raise ValueError(f"user {user_id!r}: roles must be a list of strings")
            users[user_id] = UserInfo(user_id, name, frozenset(roles))
        return cls(users)

    def display_name(self, user_id: str) -> str:
        info = self._users.get(user_id)
        return info.display_name if info is not None else user_id

    def auditors(self) -> list[str]:
        return sorted(u.user_id for u in self._users.values() if "auditor" in u.roles)

    def all(self) -> list[UserInfo]:
        return [self._users[k] for k in sorted(self._users)]
