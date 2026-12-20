"""Write the application API's OpenAPI schema for frontend type generation.

    uv run python scripts/export_openapi.py && (cd frontend && npm run gen:api)

CI regenerates both files and fails if they differ from the committed copies.
"""

import json
from pathlib import Path

from abb_api.config import Settings
from abb_api.main import create_app

OUTPUT = Path(__file__).resolve().parents[1] / "services" / "api" / "openapi.json"


def main() -> None:
    # The app factory does not connect at construction time, so a placeholder URL is enough.
    app = create_app(Settings(database_url="postgresql+asyncpg://unused/unused"))
    OUTPUT.write_text(json.dumps(app.openapi(), indent=2, ensure_ascii=False) + "\n")
    print(
        f"wrote {OUTPUT.relative_to(Path.cwd()) if OUTPUT.is_relative_to(Path.cwd()) else OUTPUT}"
    )


if __name__ == "__main__":
    main()
