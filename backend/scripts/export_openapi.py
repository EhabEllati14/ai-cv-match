"""Write the API's OpenAPI schema for the frontend type generator (spec 02 §5)."""

import json
import sys
from pathlib import Path

from app.core.config import Settings
from app.main import create_app

if __name__ == "__main__":
    out = Path(sys.argv[1]) if len(sys.argv) > 1 else Path("openapi.json")
    settings = Settings(_env_file=None, app_env="test", llm_provider="fake")  # type: ignore[call-arg]
    schema = create_app(settings).openapi()
    out.write_text(json.dumps(schema, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    print(f"wrote {out}")
