"""Export the authoritative API schema without starting infrastructure clients."""

from __future__ import annotations

import json
from pathlib import Path

from runsentry_api import create_app


def main() -> None:
    destination = Path(__file__).parents[1] / "openapi" / "openapi.json"
    destination.parent.mkdir(parents=True, exist_ok=True)
    destination.write_text(
        json.dumps(create_app().openapi(), indent=2, sort_keys=True) + "\n",
        encoding="utf-8",
    )
    print(destination)


if __name__ == "__main__":
    main()
