"""Gives the pictures that the tests of the iPad app have taken the names they have there.

python3 tools/name_pictures.py FROM TO
"""

import json
import shutil
import subprocess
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
            if file.suffix not in (".png", ".jpg", ".jpeg", ".heic"):
                continue
            upright = name.removesuffix(" turned")
            copy = named / f"{upright}{file.suffix}"
            shutil.copy(taken / file, copy)
            if name != upright:
                subprocess.run(["sips", "--rotate", "270", copy], check=True, stdout=subprocess.DEVNULL)
            print(upright)


if __name__ == "__main__":
    main()
