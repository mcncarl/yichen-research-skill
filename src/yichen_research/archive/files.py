"""Write saved material without replacing, following or deleting anything that already exists."""

from __future__ import annotations

import hashlib
import json
import re
import unicodedata
from pathlib import Path
from typing import Any, Dict, Iterable, Optional, Tuple

# Zero-width spaces, BOM and bidi overrides. ZWJ/ZWNJ stay so emoji survive.
INVISIBLE_CHARS = dict.fromkeys(
    map(ord, "\u200b\ufeff\u202a\u202b\u202c\u202d\u202e\u2066\u2067\u2068\u2069"), None)


class SaveError(RuntimeError):
    """A stable code for the report. Messages never carry a full link, credential or upstream body."""

    def __init__(self, code: str, message: str, **details: Any) -> None:
        super().__init__(message)
        self.code = code
        self.message = message
        self.details = details


def new_dir(base: Path) -> Path:
    """Create a directory that did not exist. A taken name moves on to -run-2, -run-3 and so on."""
    base = Path(base).expanduser().absolute()
    try:
        base.parent.mkdir(parents=True, exist_ok=True)
        for counter in range(1, 1000):
            candidate = base if counter == 1 else base.with_name(f"{base.name}-run-{counter}")
            try:
                candidate.mkdir(mode=0o700)
            except FileExistsError:
                continue
            return candidate.resolve()
    except OSError as exc:
        raise SaveError("output_unavailable", "The output directory cannot be created.") from exc
    raise SaveError("output_unavailable", "No free name is left for the output directory.")


def write_text(path: Path, text: str) -> Path:
    with path.open("x", encoding="utf-8", newline="\n") as handle:
        handle.write(text)
    return path


def write_json(path: Path, payload: Any) -> Path:
    return write_text(path, json.dumps(payload, ensure_ascii=False, indent=2) + "\n")


def finish_part(partial: Path, path: Path) -> Path:
    """Give a completed .part file its final name. An existing file is never replaced."""
    if path.exists() or path.is_symlink():
        raise FileExistsError(str(path))
    partial.rename(path)
    return path


def write_bytes(path: Path, data: bytes) -> Path:
    partial = path.with_name(path.name + ".part")
    with partial.open("xb") as handle:
        handle.write(data)
    return finish_part(partial, path)


def describe(path: Path, root: Path) -> Dict[str, Any]:
    """Relative path, size and hash, so a later check does not depend on this machine's folders."""
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(chunk)
    return {"path": path.relative_to(root).as_posix(), "bytes": path.stat().st_size, "sha256": digest.hexdigest()}


def safe_name(*texts: Any, chars: int = 60, size: int = 150) -> str:
    """A readable file name part from the first text that yields one. Every candidate may come from outside.

    Separators, control characters and leading dots never survive. Neither does $, which yt-dlp expands in paths.
    """
    for text in texts:
        value = unicodedata.normalize("NFC", str(text or "")).translate(INVISIBLE_CHARS)
        value = "".join(" " if unicodedata.category(ch) in {"Cc", "Cf", "Cs", "Zl", "Zp"} else ch for ch in value)
        value = re.sub(r"\s+", " ", re.sub(r'[\\/:*?"<>|#^\[\]$`]', "_", value))
        value = re.sub(r"_{2,}", "_", value).strip(" ._-")[:chars]
        value = value.encode("utf-8")[:size].decode("utf-8", errors="ignore").strip(" ._-")
        if value:
            return value
    return "item"


def plain(text: Optional[str]) -> str:
    """Text written by someone else. A tag stays readable but never becomes live HTML in a Markdown viewer."""
    return re.sub(r"<(?=[A-Za-z/!?])", "&lt;", text or "")  # a backslash could be undone by one in the text


def fence(code: str, shortest: int) -> str:
    """Backticks that the quoted text cannot close early."""
    return "`" * max(shortest, max((len(run) for run in re.findall(r"`+", code)), default=0) + 1)


def document(fields: Iterable[Tuple[str, Any]], title: Optional[str], body: str) -> str:
    """One Markdown file. JSON-quoted values keep a hostile title from adding front matter keys."""
    lines = ["---"]
    lines.extend(f"{key}: {json.dumps(value, ensure_ascii=False)}" for key, value in fields if value not in (None, "", []))
    lines.append("---")
    if title:
        lines.extend(["", "# " + plain(re.sub(r"\s+", " ", title).strip())])
    return "\n".join(lines) + "\n\n" + body.strip() + "\n"
