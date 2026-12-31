#!/usr/bin/env python3
"""Decide whether a new release becomes `latest`. Prints true or false.

`latest` only ever moves forward, so a fix for an older version (v1.10.4 after v2.0.1) does not take it back.
A release candidate becomes `latest` only as long as there is no final release.

Reads the versions.json of the documentation from standard input:

    git show origin/gh-pages:versions.json | python scripts/should_update_latest.py v0.2.0
"""

import json
import sys

from packaging.version import Version


def becomes_latest(new: str, versions: list[dict]) -> bool:
    current = next(
        (entry["version"] for entry in versions if "latest" in entry["aliases"]), None
    )
    if current is None:
        return True
    if Version(new).is_prerelease and not Version(current).is_prerelease:
        return False
    return Version(new) >= Version(current)


if __name__ == "__main__":
    print(str(becomes_latest(sys.argv[1], json.load(sys.stdin))).lower())
