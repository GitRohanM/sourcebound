"""Run with the pinned upstream docs environment, from the FastAPI checkout."""

import sys
from pathlib import Path

sys.path.insert(0, str(Path("scripts").resolve()))
import docs

config = docs.stage_zensical_docs("en")
# FastAPI rewrites staged Markdown using the OS newline convention. Its include
# extension runs before newline normalization and requires '*' then '}' then LF.
for path in (config.parent / "content").rglob("*.md"):
    raw = path.read_bytes()
    if b"\r\n" in raw:
        path.write_bytes(raw.replace(b"\r\n", b"\n"))
docs.build_zensical_config(config)
docs.copy_zensical_stage_to_site("en")
