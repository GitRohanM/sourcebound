"""Export the API without opening a database connection or instantiating providers."""

import json
from pathlib import Path

from .main import app

if __name__ == "__main__":
    path = Path(__file__).with_name("openapi.json")
    path.write_text(json.dumps(app.openapi(), indent=2, sort_keys=True) + "\n", encoding="utf8")
