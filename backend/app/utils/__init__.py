"""Shared utility helpers."""

import re
from datetime import UTC, datetime
from pathlib import Path
from urllib.parse import quote

_CONTROL_CHARS_RE = re.compile(r"[\x00-\x1f\x7f]+")
_UNSAFE_FILENAME_CHARS_RE = re.compile(r'["\'\\/;]+')


def utc_now() -> datetime:
    """Return current UTC timestamp."""
    return datetime.now(UTC)


def sanitize_filename(filename: str | None, *, fallback: str = "resume") -> str:
    """Normalize a user-supplied filename, stripping paths, quotes, and control chars."""
    raw = (filename or "").replace("\\", "/")
    base = Path(raw).name if raw else ""
    cleaned = _CONTROL_CHARS_RE.sub("", base)
    cleaned = _UNSAFE_FILENAME_CHARS_RE.sub("_", cleaned)
    cleaned = " ".join(cleaned.split()).strip(" .")
    if not cleaned:
        return fallback
    return cleaned[:255]


def build_content_disposition(filename: str | None, *, fallback: str = "resume") -> str:
    """Build a header-injection-safe Content-Disposition attachment header."""
    safe_utf8 = sanitize_filename(filename, fallback=fallback)
    ascii_name = safe_utf8.encode("ascii", "ignore").decode("ascii").strip(" .")
    if not ascii_name:
        ext = Path(safe_utf8).suffix
        ascii_ext = ext.encode("ascii", "ignore").decode("ascii")
        ascii_name = f"{fallback}{ascii_ext}" if ascii_ext else fallback

    if ascii_name == safe_utf8:
        return f'attachment; filename="{ascii_name}"'

    encoded = quote(safe_utf8, safe="")
    return f"attachment; filename=\"{ascii_name}\"; filename*=UTF-8''{encoded}"
