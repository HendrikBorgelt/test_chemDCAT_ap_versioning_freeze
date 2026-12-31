"""The commands of the GitHub CLI that the workflows use. Anything else is an error, so that nothing goes unnoticed."""

import argparse
import json
import os
import re
import subprocess
import sys

from github import state

# command -> permission that the token of the job needs, as in `permissions:` of the workflow
COMMANDS = {
    ("pr", "list"): "pull-requests: read",
    ("pr", "create"): "pull-requests: write",
    ("issue", "list"): "issues: read",
    ("issue", "create"): "issues: write",
    ("issue", "close"): "issues: write",
}


def main() -> int:
    kind, action = sys.argv[1:3]
    scope, _, level = COMMANDS[kind, action].partition(": ")
    if not os.environ.get("GH_TOKEN"):
        sys.exit(
            "gh: To use GitHub CLI in a GitHub Actions workflow, set the GH_TOKEN environment variable."
        )
    granted = json.loads(os.environ["SIMULATED_PERMISSIONS"]).get(scope)
    if granted != "write" and granted != level:
        sys.exit(f"gh: Resource not accessible by integration (needs {scope}: {level})")
    if subprocess.run(["git", "rev-parse"], capture_output=True).returncode:
        sys.exit("gh: not a git repository, and GH_REPO is not set")

    parser = argparse.ArgumentParser(prog=f"gh {kind} {action}")
    options = {
        ("pr", "list"): ["head", "state", "json", "jq"],
        ("pr", "create"): ["base", "head", "title", "body"],
        ("issue", "list"): ["state", "search", "json", "jq"],
        ("issue", "create"): ["title", "body"],
        ("issue", "close"): ["comment"],
    }
    for option in options[kind, action]:
        parser.add_argument(
            f"--{option}", required=option not in ("comment", "head", "search")
        )
    if action == "close":
        parser.add_argument("number", type=int)
    args = parser.parse_args(sys.argv[3:])

    with state(os.environ["GITHUB_REPOSITORY"]) as data:
        entries = data[kind]
        if action == "list":
            found = [e for e in entries if args.state in ("all", e["state"])]
            if kind == "pr" and args.head:
                found = [e for e in found if e["head"] == args.head]
            if kind == "issue" and args.search:
                title = re.fullmatch(r'in:title "(.*)"', args.search)[1]
                found = [e for e in found if title.lower() in e["title"].lower()]
            fields = args.json.split(",")
            output = json.dumps([{field: e[field] for field in fields} for e in found])
            return subprocess.run(
                ["jq", "--raw-output", args.jq], input=output, text=True
            ).returncode
        if action == "create":
            if kind == "pr" and any(
                e["head"] == args.head and e["state"] == "open" for e in entries
            ):
                sys.exit(f"gh: a pull request for branch {args.head} already exists")
            data["last"] = data.get("last", 0) + 1
            entries.append({"number": data["last"], "state": "open", **vars(args)})
            print(
                f"https://github.com/{os.environ['GITHUB_REPOSITORY']}/{kind}/{data['last']}"
            )
        if action == "close":
            entry = next(e for e in entries if e["number"] == args.number)
            entry.update(state="closed", comment=args.comment)
    return 0


if __name__ == "__main__":
    sys.exit(main())
