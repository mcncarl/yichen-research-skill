"""Optional helpers that stay outside this package.

A bookmark export only supplies links. Speech recognition runs in a separately installed yichen-asr Skill, and only
when the user names an engine for this command. Nothing here is installed, signed in to or paid for automatically.
"""

from __future__ import annotations

import json
import os
import re
import sys
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

from ..providers.social_free.http_utils import tool_environment, trusted_tool_path
from .files import SaveError, new_dir
from .video import run_tool

ASR_INSTALL = "npx skills add mcncarl/yichen-skills --skill yichen-asr"
ARCHIVE_INSTALL = "npx skills add mcncarl/yichen-skills --skill yichen-content-archive"
ENGINES = ("whisper", "stepfun")
MAX_LINK_FILE = 1024 * 1024
TRANSCRIBE_SECONDS = 2 * 60 * 60
# Share texts put Chinese punctuation or the next word right behind a link.
_LINK = re.compile(r"https?://[^\s<>\"'`，。；：、！？（）《》「」『』【】“”‘’…]+", re.I)


def read_links(name: str) -> List[str]:
    """Every link of a text file in reading order. # comments are skipped, duplicates are dropped."""
    path = Path(name).expanduser()
    if not path.is_file():
        raise ValueError("The link file does not exist.")
    if path.stat().st_size > MAX_LINK_FILE:
        raise ValueError("The link file is larger than 1 MiB. Split it first.")
    try:
        text = path.read_bytes().decode("utf-8-sig")
    except UnicodeDecodeError as exc:
        raise ValueError("The link file must be UTF-8 text.") from exc
    found: List[str] = []
    for line in text.splitlines():
        for link in [] if line.lstrip().startswith("#") else _LINK.findall(line):
            link = link.rstrip(".,;:!?")
            if link not in found:
                found.append(link)
    if not found:
        raise ValueError("The link file contains no public links.")
    return found


def find_asr() -> Optional[Path]:
    """The transcription script of an installed yichen-asr. An explicit YICHEN_ASR_HOME never falls back."""
    chosen = os.environ.get("YICHEN_ASR_HOME", "").strip()
    home = Path.home()
    roots = [Path(chosen).expanduser()] if chosen else [
        Path(__file__).resolve().parents[4] / "yichen-asr",
        *(home / folder / "skills/yichen-asr" for folder in (".agents", ".claude", ".codex")),
    ]
    for root in roots:
        script = root / "scripts" / "transcribe.py"
        if trusted_tool_path(script):
            return script
    return None


def _environment(engine: str) -> Dict[str, str]:
    """The minimal tool environment. The paid engine additionally receives its own settings and nothing else."""
    env = tool_environment()
    if engine == "stepfun":
        env.update({name: value for name, value in os.environ.items()
                    if name in {"STEP_API_KEY", "STEPFUN_API_KEY"} or name.startswith("YICHEN_STEP_ASR_")})
    env.update({name: os.environ[name] for name in ("HF_HOME", "HF_ENDPOINT", "XDG_CACHE_HOME") if name in os.environ})
    return env


def _report(text: str) -> Dict[str, Any]:
    """The last JSON object a yichen-asr command printed."""
    decoder, found = json.JSONDecoder(), {}
    at = text.find("{")
    while at >= 0:
        try:
            value, end = decoder.raw_decode(text, at)
        except ValueError:
            at = text.find("{", at + 1)
            continue
        if isinstance(value, dict):
            found = value
        at = text.find("{", end)
    return found


def transcribe(source: Path, folder: Path, engine: str, title: str = "") -> Tuple[str, Dict[str, Any]]:
    """Transcript text and a short record. Raise SaveError when the companion is missing or did not finish.

    An error detail named started means the engine ran, so a paid one may have charged the user's own account.
    """
    script = find_asr()
    if script is None:
        raise SaveError("companion_missing", "Local transcription needs the yichen-asr Skill.", install=ASR_INSTALL)
    target = new_dir(folder / "transcript")
    try:
        code, out, err = run_tool([sys.executable, "-I", "-B", str(script), "--input", str(source), "--output-dir", str(target),
                                   "--asr-engine", engine, "--title=" + (title or source.stem)],
                                  TRANSCRIBE_SECONDS, env=_environment(engine))
    except SaveError as exc:
        exc.details["started"] = exc.code != "tool_unavailable"
        raise
    if code:
        report = _report(err)
        reason = report.get("category") if re.fullmatch(r"[a-z_]{3,40}", str(report.get("category"))) else "transcription_failed"
        install = [c for c in report.get("install_commands") or [] if isinstance(c, str)][:3]
        # Exit code 2 means yichen-asr refused before it sent anything.
        raise SaveError(reason, "yichen-asr did not finish this transcript.", started=code != 2,
                        **({"install": install} if install else {}))
    texts = sorted(path for path in target.glob("*transcript_full.txt") if path.is_file() and not path.is_symlink())
    text = texts[0].read_text(encoding="utf-8", errors="replace").strip() if texts else ""
    if not text:
        raise SaveError("transcription_failed", "yichen-asr returned no transcript text.", started=True)
    report = _report(out)
    return text, {"engine": engine, "paid": bool(report.get("paid", engine != "whisper")),
                  "model": report.get("asr_model") if isinstance(report.get("asr_model"), str) else None}
