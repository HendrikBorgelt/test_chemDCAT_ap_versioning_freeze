"""A small copy of GitHub: repositories with pull requests, issues and a website."""

from __future__ import annotations

import contextlib
import fcntl
import json
import shutil
import subprocess
import threading
import time
import urllib.error
import urllib.request
from collections import defaultdict
from collections.abc import Iterator
from pathlib import Path
from typing import Any

WORK = Path("/work")
# <owner>/<name>.git and <owner>/<name>.json for each repository
ROOT = WORK / "github"
# Working folders and logs of the workflow runs, see actions.py
RUNS = WORK / "runs"
LOGS = WORK / "logs"
# Certificates and addresses that do not work, see pages.py
TLS = WORK / "tls"
BLOCKED = WORK / "blocked"

# Settings of git on the computer of a maintainer. The last one converts the line endings
# of files that come from Windows.
MAINTAINER = (
    *("-c", "user.name=Maintainer"),
    *("-c", "user.email=maintainer@example.org"),
    *("-c", "core.autocrlf=input"),
)


class Failure(Exception):
    """Something did not go as it should."""


def command(*args: str, cwd: Path | None = None) -> str:
    result = subprocess.run(args, cwd=cwd, capture_output=True, text=True)
    if result.returncode:
        raise Failure(f"{' '.join(args)}\n{result.stdout}{result.stderr}")
    return result.stdout.rstrip("\n")


def commit(folder: Path, message: str) -> None:
    options = ("--quiet", "--allow-empty", "--message", message)
    command("git", *MAINTAINER, "add", "--all", cwd=folder)
    command("git", *MAINTAINER, "commit", *options, cwd=folder)


@contextlib.contextmanager
def state(slug: str) -> Iterator[dict[str, Any]]:
    """Pull requests and issues of a repository, for one reader or writer at a time."""
    path = ROOT / f"{slug}.json"
    with open(path.with_suffix(".lock"), "w") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        data = {"pr": [], "issue": []}
        if path.exists():
            data = json.loads(path.read_text())
        yield data
        path.write_text(json.dumps(data, indent=2))


class Repository:
    def __init__(self, slug: str):
        self.slug = slug
        self.path = ROOT / f"{slug}.git"
        # For `concurrency:` in the workflows, see actions.py
        self.groups: dict[str, threading.Lock] = defaultdict(threading.Lock)

    def git(self, *args: str) -> str:
        return command("git", "-C", str(self.path), *args)

    @contextlib.contextmanager
    def maintainer(self, branch: str = "main") -> Iterator[Path]:
        """A clone on the computer of a maintainer. Commits are pushed at the end."""
        folder = WORK / "maintainer" / self.slug
        shutil.rmtree(folder, ignore_errors=True)
        options = ("--quiet", "--branch", branch)
        command("git", "clone", *options, str(self.path), str(folder))
        yield folder
        command("git", "push", "--quiet", "origin", branch, cwd=folder)

    # Pull requests and issues

    @property
    def pull_requests(self) -> list[dict[str, Any]]:
        with state(self.slug) as data:
            return data["pr"]

    @property
    def issues(self) -> list[dict[str, Any]]:
        with state(self.slug) as data:
            return data["issue"]

    def merge(self, pull_request: dict[str, Any]) -> None:
        merge = ("merge", "--quiet", "--no-ff", f"origin/{pull_request['head']}")
        with self.maintainer(pull_request["base"]) as folder:
            command("git", *MAINTAINER, *merge, cwd=folder)
        with state(self.slug) as data:
            for entry in data["pr"]:
                if entry["number"] == pull_request["number"]:
                    entry["state"] = "merged"

    # The website

    def versions(self) -> dict[str, dict[str, Any]]:
        """version -> its entry in versions.json, from which the version menu is made"""
        entries = json.loads(self.git("show", "gh-pages:versions.json"))
        return {entry["version"]: entry for entry in entries}

    def latest(self) -> str:
        versions = self.versions().items()
        return next(name for name, entry in versions if "latest" in entry["aliases"])

    def is_hidden(self, version: str) -> bool:
        return bool(self.versions()[version].get("properties", {}).get("hidden"))

    def wait_until_online(self) -> None:
        """Wait until the website shows what was pushed last."""
        owner, name = self.slug.split("/")
        pushed = self.git("rev-parse", "gh-pages")
        address = f"https://{owner}.github.io/{name}/versions.json"
        for _ in range(60):
            with contextlib.suppress(urllib.error.HTTPError):
                with urllib.request.urlopen(address, timeout=30) as answer:
                    if answer.headers["X-Commit"] == pushed:
                        return
            time.sleep(1)
        raise Failure(f"The website of {self.slug} was not updated")
