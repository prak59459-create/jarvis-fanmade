"""Gives the pictures that the tests have taken the names they have there.

python3 tools/name_pictures.py FROM TO
"""

import json
import shutil
import sys
from pathlib import Path


def main() -> None:
    taken, named = Path(sys.argv[1]), Path(sys.argv[2])
    named.mkdir(exist_ok=True)
    for test in json.loads((taken / "manifest.json").read_text()):
        for picture in test["attachments"]:
            file = Path(picture["exportedFileName"])
            # It goes on with a number and an id.
            name = picture["suggestedHumanReadableName"].rsplit("_", 2)[0]
            if file.suffix in (".png", ".jpg", ".jpeg", ".heic"):
                shutil.copy(taken / file, named / f"{name}{file.suffix}")
                print(name)


if __name__ == "__main__":
    main()
