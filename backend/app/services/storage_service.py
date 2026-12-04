"""Private local file storage for uploaded candidate resumes."""

from pathlib import Path
from uuid import UUID, uuid4

from app.core.config import get_settings
from app.core.exceptions import NotFoundError


class LocalResumeStorage:
    """Stores original resume binaries under a non-public per-user directory."""

    def __init__(self, base_dir: str | None = None) -> None:
        settings = get_settings()
        self._root = Path(base_dir or settings.resume_storage_dir).resolve()
        self._root.mkdir(parents=True, exist_ok=True)

    def save_bytes(self, *, user_id: UUID, extension: str, data: bytes) -> str:
        """Persist bytes using a randomized UUID storage key."""
        clean_ext = extension.lower() if extension.startswith(".") else f".{extension.lower()}"
        user_dir = (self._root / str(user_id)).resolve()
        if not user_dir.is_relative_to(self._root):
            raise ValueError("Invalid storage path")
        user_dir.mkdir(parents=True, exist_ok=True)

        filename = f"{uuid4()}{clean_ext}"
        target = (user_dir / filename).resolve()
        target.write_bytes(data)
        return f"{user_id}/{filename}"

    def read_bytes(self, storage_key: str) -> bytes:
        """Read stored resume bytes after verifying path containment."""
        target = self._resolve_key(storage_key)
        if not target.exists():
            raise NotFoundError("Stored resume file could not be found")
        return target.read_bytes()

    def delete(self, storage_key: str) -> None:
        """Delete stored resume binary if present."""
        target = self._resolve_key(storage_key)
        if target.exists():
            target.unlink()

    def _resolve_key(self, storage_key: str) -> Path:
        target = (self._root / storage_key).resolve()
        if not target.is_relative_to(self._root):
            raise ValueError("Path traversal detected in storage key")
        return target
