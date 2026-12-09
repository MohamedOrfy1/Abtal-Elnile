"""Write the OpenAPI spec generated from the FastAPI routes to contracts/openapi.yaml.

Run through `just contracts`. CI runs it too and fails if the committed file changes, so the spec
in the repo is always the one the code serves (API contracts: "Keeping contracts honest").
"""

import sys
from pathlib import Path

import yaml

from abtal.app import create_app

OUTPUT = Path(__file__).resolve().parents[2] / "contracts" / "openapi.yaml"
HEADER = "# Generated from the FastAPI routes by `just contracts`. Do not edit by hand.\n"


def render() -> str:
    spec = create_app().openapi()
    return HEADER + yaml.safe_dump(spec, sort_keys=False, allow_unicode=True, width=100)


def main() -> int:
    text = render()
    previous = OUTPUT.read_text(encoding="utf-8") if OUTPUT.exists() else None
    if text == previous:
        print(f"{OUTPUT.name} is up to date")
        return 0
    OUTPUT.parent.mkdir(parents=True, exist_ok=True)
    OUTPUT.write_text(text, encoding="utf-8")
    print(f"wrote {OUTPUT}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
