"""Revision IDs derived from the frozen pages and each encoder's document format."""

import json
from pathlib import Path

INDEXES = json.loads(Path(__file__).with_suffix(".json").read_text(encoding="utf-8"))
