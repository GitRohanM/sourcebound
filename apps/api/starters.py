"""The public question allowlist contains no evaluation labels or evidence."""

import json
from pathlib import Path

STARTERS = json.loads(Path(__file__).with_name("starters.json").read_text(encoding="utf8"))
PUBLIC = frozenset(STARTERS.values())
