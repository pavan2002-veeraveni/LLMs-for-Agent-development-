"""Safe archive ingestion and candidate entry-point discovery."""

from __future__ import annotations

import zipfile
from pathlib import Path, PurePosixPath

from .config import MAX_ARCHIVE_FILES, MAX_UNPACKED_BYTES


class IngestionError(ValueError):
    """Raised when a candidate archive or folder is unsafe or unsupported."""


def unpack_submission(archive: Path, destination: Path) -> Path:
    """Safely extract a ZIP submission into destination with traversal and bomb guards."""
    destination.mkdir(parents=True, exist_ok=True)
    dest_resolved = destination.resolve()
    total = 0
    with zipfile.ZipFile(archive) as zf:
        entries = zf.infolist()
        if not entries:
            raise IngestionError("Archive is empty")
        if len(entries) > MAX_ARCHIVE_FILES:
            raise IngestionError("Archive has too many files")
        for item in entries:
            name = item.filename.replace("\\", "/")
            p = PurePosixPath(name)
            mode = item.external_attr >> 16
            if (
                p.is_absolute()
                or ".." in p.parts
                or (p.parts and ":" in p.parts[0])
                or (mode & 0o170000) == 0o120000
            ):
                raise IngestionError(f"Unsafe archive path: {name}")
            total += item.file_size
            if total > MAX_UNPACKED_BYTES:
                raise IngestionError("Unpacked archive exceeds size limit")
            target = (destination / Path(*p.parts)).resolve()
            if dest_resolved not in target.parents and target != dest_resolved:
                raise IngestionError(f"Archive path escapes workspace: {name}")
        zf.extractall(destination)
    return destination


def discover_entry(root: Path) -> list[str]:
    """Identify the primary Python or Node.js entry point in a submission folder."""
    if not root.exists() or not root.is_dir():
        raise IngestionError(f"Submission directory does not exist: {root}")
    candidates = ["agent.py", "main.py", "app.py", "index.js", "main.js"]
    files: dict[str, Path] = {}
    for p in sorted(root.rglob("*")):
        if p.is_file() and len(p.relative_to(root).parts) <= 3:
            files.setdefault(p.name.lower(), p)
    for candidate in candidates:
        if candidate in files:
            p = files[candidate]
            rel = str(p.relative_to(root))
            return ["node", rel] if p.suffix.lower() == ".js" else ["python", rel]
    py = sorted(p for p in root.rglob("*") if p.is_file() and p.suffix.lower() == ".py")
    if py:
        return ["python", str(py[0].relative_to(root))]
    js = sorted(p for p in root.rglob("*") if p.is_file() and p.suffix.lower() == ".js")
    if js:
        return ["node", str(js[0].relative_to(root))]
    raise IngestionError("No supported Python or Node.js entry point found")
