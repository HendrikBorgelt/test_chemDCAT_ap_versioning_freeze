#!/usr/bin/env python3
"""Check whether the published versions of this profile still lead to what they were released with.

A published version is
    fixed       if all of its imports are versioned addresses that work
    not fixed   if an import follows `latest` or a local file: what it leads to depends on when and where it is used
    broken      if an import with a fixed version cannot be loaded any more

Writes compatibility.html, a table of all versions, and badge.json for shields.io. Prints the status of the version that
is `latest` in the form that $GITHUB_OUTPUT expects.

Usage:
    python scripts/check_compatibility.py --out DIR
"""

from __future__ import annotations

import argparse
import html
import json
import sys
import urllib.error
from dataclasses import dataclass, field
from datetime import UTC, datetime
from pathlib import Path

from freeze_imports import Config, VersioningError, fetch, read_imports

FIXED, NOT_FIXED, BROKEN = "fixed", "not fixed", "broken"


@dataclass
class Result:
    version: str
    is_latest: bool
    status: str = FIXED
    upstream: dict[str, str] = field(
        default_factory=dict
    )  # name of the upstream profile -> imported version
    details: list[str] = field(default_factory=list)

    def report(self, status: str, detail: str) -> None:
        if self.status != BROKEN:
            self.status = status
        if detail not in self.details:
            self.details.append(detail)


def works(url: str) -> bool:
    try:
        fetch(url)
    except OSError:
        return False
    return True


def check(config: Config, version: str, is_latest: bool) -> Result:
    result = Result(version, is_latest)
    files = 0
    for name in config.files:
        try:
            text = fetch(f"{config.pages}/{version}/schema/{name}.yaml")
        except urllib.error.HTTPError as error:
            if error.code != 404:
                raise
            continue  # a file that did not exist yet in this version
        files += 1
        try:
            imports = read_imports(text, config)
        except VersioningError as error:
            result.report(NOT_FIXED, str(error))
            continue
        for imp in imports:
            if imp.file is None:
                continue
            if imp.is_upstream:
                result.upstream[imp.file.source] = imp.version or "latest"
            if imp.is_local:
                result.report(NOT_FIXED, "imports local files")
            elif not imp.is_pinned:
                result.report(NOT_FIXED, f"imports the latest {imp.file.name}")
            elif not works(f"{imp.file.url(imp.version)}.yaml"):
                result.report(BROKEN, f"{imp.file.name} {imp.version} is not available")
    if not files:
        result.report(BROKEN, "no schema files found")
    return result


def check_all(config: Config) -> list[Result]:
    """Check all published versions, in the order of the version menu of the documentation."""
    entries = json.loads(fetch(f"{config.pages}/versions.json"))
    released = [entry for entry in entries if entry["version"] != "dev"]
    return [
        check(config, entry["version"], "latest" in entry["aliases"])
        for entry in released
    ]


def badge(results: list[Result]) -> dict:
    others = sum(result.status != FIXED for result in results)
    if any(result.is_latest and result.status == BROKEN for result in results):
        color, message = "red", "latest version broken"
    elif not others:
        color, message = "brightgreen", "all versions fixed"
    else:
        color = "yellow" if others * 2 >= len(results) else "yellowgreen"
        message = f"{others} of {len(results)} versions not fixed"
    return {
        "schemaVersion": 1,
        "label": "schema imports",
        "message": message,
        "color": color,
    }


def table(config: Config, results: list[Result]) -> str:
    colors = {FIXED: "#1a7f37", NOT_FIXED: "#9a6700", BROKEN: "#cf222e"}
    rows = "\n".join(
        f'<tr><td><a href="{result.version}/">{result.version}</a>{" (latest)" if result.is_latest else ""}</td>'
        + "".join(
            f"<td>{html.escape(result.upstream.get(name, '-'))}</td>"
            for name in config.upstream
        )
        + f'<td style="color:{colors[result.status]}">{result.status}</td>'
        + f"<td>{html.escape('; '.join(result.details))}</td></tr>"
        for result in results
    )
    headings = "".join(f"<th>{html.escape(name)}</th>" for name in config.upstream)
    return f"""<!DOCTYPE html>
<html lang="en">
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>Imports of the published versions</title>
<style>
  body {{ font: 16px/1.5 system-ui, sans-serif; max-width: 60rem; margin: 2rem auto; padding: 0 1rem; color: #1f2328; }}
  table {{ border-collapse: collapse; width: 100%; }}
  th, td {{ text-align: left; padding: .4rem .75rem; border: 1px solid #d1d9e0; }}
  th {{ background: #f6f8fa; }}
</style>
<h1>Imports of the published versions</h1>
<p>Checked on {datetime.now(UTC):%Y-%m-%d}. A version is <b>fixed</b> if all of its imports are versioned
addresses that work. It is <b>not fixed</b> if it imports whatever is the latest version or a local file, and
<b>broken</b> if a version that it imports is no longer available.</p>
<table>
<tr><th>Version</th>{headings}<th>Status</th><th>Reason</th></tr>
{rows}
</table>
</html>
"""


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter
    )
    parser.add_argument(
        "--config",
        type=Path,
        help="default: versioning.toml in the root of the repository",
    )
    parser.add_argument("--out", type=Path, required=True)
    args = parser.parse_args(argv)
    config = Config(args.config)

    results = check_all(config)
    for result in results:
        upstream = ", ".join(
            f"{name} {version}" for name, version in result.upstream.items()
        )
        print(
            f"{result.version:<12} {result.status:<10} {upstream:<24} {'; '.join(result.details)}",
            file=sys.stderr,
        )
    args.out.mkdir(parents=True, exist_ok=True)
    (args.out / "compatibility.html").write_text(
        table(config, results), encoding="utf-8"
    )
    (args.out / "badge.json").write_text(
        json.dumps(badge(results), indent=2) + "\n", encoding="utf-8"
    )
    print(
        "latest="
        + next((result.status for result in results if result.is_latest), "none")
    )
    return 0


if __name__ == "__main__":
    sys.exit(main())
