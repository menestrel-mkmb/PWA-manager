"""Path helpers for IDs received from users, CLI and recovery actions."""
from __future__ import annotations

from pathlib import Path


class InvalidPathError(ValueError):
    """A path fragment is not a safe single component under its root."""


def safe_component(value: str, *, field: str = "id") -> str:
    """Reject empty, absolute, NUL and separator-bearing single names."""
    if not isinstance(value, str) or not value.strip():
        raise InvalidPathError(f"Invalid {field}: must not be empty")
    if "\x00" in value or "/" in value or "\\" in value or value in (".", ".."):
        raise InvalidPathError(
            f"Invalid {field}: must be a single path component"
        )
    if Path(value).is_absolute():
        raise InvalidPathError(f"Invalid {field}: must not be absolute")
    return value


def resolve_under(root: Path, value: str, *, field: str = "id") -> Path:
    """Resolve one child of `root`, rejecting symlink and traversal escapes."""
    name = safe_component(value, field=field)
    root_resolved = root.resolve()
    target = root / name
    resolved = target.resolve(strict=False)
    if resolved == root_resolved or root_resolved not in resolved.parents:
        raise InvalidPathError(f"Invalid {field}: path escapes its root")
    return target
