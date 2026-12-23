"""Read a user-supplied list of links for posts. No network access or exports."""
import re
from pathlib import Path
from typing import List

MAX_LINK_FILE = 1024 * 1024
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
    found = {}
    for line in text.splitlines():
        if line.lstrip().startswith("#"):
            continue
        for link in _LINK.findall(line):
            link = link.rstrip(".,;:!?")
            found[link] = None
    if not found:
        raise ValueError("The link file contains no public links.")
    return list(found)
