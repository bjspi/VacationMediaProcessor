"""Print the text of a release: the section of its version in the changelog. Usage: release_notes.py v1.2.3

Releases are described by hand in CHANGELOG.md. A version without a section stops the build before anything is published.
"""

import re
import sys
from pathlib import Path

_CHANGELOG = Path(__file__).parents[1] / "CHANGELOG.md"
_REPOSITORY_URL = "https://github.com/bjspi/VacationMediaProcessor"


def release_notes(changelog: str, version: str) -> str:
    """Return what stands between the heading of a version and the next version."""
    section = re.search(rf"^## {re.escape(version)}(?: [^\n]*)?\n(.*?)(?=^## |\Z)", changelog, re.MULTILINE | re.DOTALL)
    if section is None or not section[1].strip():
        raise SystemExit(f"CHANGELOG.md does not describe version {version}. Add a section '## {version} · <date>'.")
    return f"{section[1].strip()}\n\n**All versions:** [Changelog]({_REPOSITORY_URL}/blob/v{version}/CHANGELOG.md)\n"


if __name__ == "__main__":
    sys.stdout.reconfigure(encoding="utf-8")
    print(release_notes(_CHANGELOG.read_text(encoding="utf-8"), sys.argv[1].removeprefix("v")), end="")
