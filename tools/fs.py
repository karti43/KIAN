from __future__ import annotations

from pathlib import Path

SAFE_ROOTS = [Path.home() / "KIAN", Path.home() / "Documents", Path.home() / "Desktop"]


def _is_safe(path: Path) -> bool:
    rp = path.resolve()
    return any(str(rp).startswith(str(root.resolve())) for root in SAFE_ROOTS)


def read_file(path: str, max_bytes: int = 200_000) -> str:
    p = Path(path).expanduser()
    if not _is_safe(p):
        raise PermissionError(f"path outside safe roots: {p}")
    with open(p, "rb") as f:
        data = f.read(max_bytes)
    return data.decode("utf-8", errors="replace")


def write_file(path: str, content: str, overwrite: bool = False) -> str:
    p = Path(path).expanduser()
    if not _is_safe(p):
        raise PermissionError(f"path outside safe roots: {p}")
    if p.exists() and not overwrite:
        raise FileExistsError(f"refuse to overwrite without overwrite=True: {p}")
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(content)
    return str(p)


def list_dir(path: str) -> list[str]:
    p = Path(path).expanduser()
    if not _is_safe(p):
        raise PermissionError(f"path outside safe roots: {p}")
    return sorted(child.name for child in p.iterdir())
