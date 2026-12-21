"""Single data source shared with the browser bundle and local automation."""

import json
from pathlib import Path

TEMPLATES = json.loads(
    Path(__file__).with_name("templates.json").read_text(encoding="utf-8")
)
