"""Write the frozen plug-in contract, version 1, to contracts/plugins/contract.v1.json.

Run through `just contracts`. The file records what ``abtal.sports.contracts`` offers a plug-in;
``tests/unit/sports/test_contract_frozen.py`` fails when the module no longer matches it, and CI
fails when this script changes the committed file. Version 1 is frozen (build step 15): regenerate
it only for a change that keeps every v1 plug-in working, and say why in the commit.
"""

import json
import sys
from pathlib import Path

from abtal.sports.contracts import SOURCE_CONTRACT_VERSION, SPORT_CONTRACT_VERSION
from abtal.sports.surface import describe

OUTPUT = (
    Path(__file__).resolve().parents[2]
    / "contracts"
    / "plugins"
    / f"contract.v{SPORT_CONTRACT_VERSION}.json"
)


def render() -> str:
    assert SPORT_CONTRACT_VERSION == SOURCE_CONTRACT_VERSION  # noqa: S101 - one file per version
    return json.dumps(describe(), indent=2, ensure_ascii=False) + "\n"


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
