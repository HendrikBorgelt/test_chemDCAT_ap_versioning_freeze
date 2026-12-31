"""Puts the two repositories on the simulated GitHub, with what they have published."""

from __future__ import annotations

import json
import os
import re
import shutil
import sys
import urllib.error
import urllib.request
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from typing import TYPE_CHECKING

from github import (
    BLOCKED,
    LOGS,
    ROOT,
    RUNS,
    TLS,
    WORK,
    Failure,
    Repository,
    command,
    commit,
)

if TYPE_CHECKING:
    from freeze_imports import Config

HERE = Path("/repos/profile")
UPSTREAM_HERE = Path("/repos/upstream")
SETUP = WORK / "setup"


def copy_working_tree(source: Path, target: Path) -> None:
    """Clone a repository on this computer, with all changes that are not committed."""
    command("git", "clone", "--quiet", "--no-hardlinks", str(source), str(target))
    command("git", "checkout", "--quiet", "-B", "main", cwd=target)
    command("git", "rm", "--quiet", "-r", ".", cwd=target)
    options = ("--cached", "--others", "--exclude-standard")
    for name in command("git", "ls-files", *options, cwd=source).splitlines():
        if (source / name).is_file():
            (target / name).parent.mkdir(parents=True, exist_ok=True)
            shutil.copyfile(source / name, target / name)
    commit(target, "State on this computer")


def clone_from_github(slug: str, target: Path) -> None:
    options = ("--quiet", "--single-branch", "--branch", "main")
    command("git", "clone", *options, f"https://github.com/{slug}", str(target))


def download(slug: str, path: str) -> bytes | None:
    """A file from the real branch gh-pages. *.github.io leads to the simulation here."""
    url = f"https://raw.githubusercontent.com/{slug}/gh-pages/{path}"
    try:
        with urllib.request.urlopen(url, timeout=30) as answer:
            return answer.read()
    except urllib.error.HTTPError as error:
        if error.code == 404:
            return None
        raise


def create_repository(source: Path, slug: str, files: list[str]) -> Repository:
    """Create a repository from a clone, and publish the schema files as in reality."""
    pages = SETUP / f"{source.name}-pages"
    pages.mkdir()
    (pages / "versions.json").write_bytes(download(slug, "versions.json"))
    entries = json.loads((pages / "versions.json").read_text())
    paths = [f"{e['version']}/schema/{name}.yaml" for e in entries for name in files]
    with ThreadPoolExecutor(12) as pool:
        contents = pool.map(lambda path: download(slug, path), paths)
        for path, content in zip(paths, contents, strict=True):
            if content is not None:
                (pages / path).parent.mkdir(parents=True, exist_ok=True)
                (pages / path).write_bytes(content)
    for entry in entries:
        for alias in entry["aliases"]:
            (pages / alias).symlink_to(entry["version"])
    command("git", "init", "--quiet", "--initial-branch=gh-pages", cwd=pages)
    commit(pages, "Published in reality")

    repository = Repository(slug)
    target = str(repository.path)
    repository.path.parent.mkdir(parents=True, exist_ok=True)
    command("git", "init", "--quiet", "--bare", target)
    command("git", "push", "--quiet", "--tags", target, "main", cwd=source)
    command("git", "push", "--quiet", target, "gh-pages", cwd=pages)
    repository.wait_until_online()
    return repository


def prepare(
    files: Path | None, upstream_files: Path | None
) -> tuple[Repository, Repository, Config]:
    """Returns the repository of this profile, the one of the upstream profile, and versioning.toml."""
    for folder in (ROOT, RUNS, LOGS, SETUP, WORK / "maintainer"):
        shutil.rmtree(folder, ignore_errors=True)
    SETUP.mkdir()
    BLOCKED.write_text("")
    authorities = Path("/etc/ssl/certs/ca-certificates.crt").read_text()
    (TLS / "bundle.pem").write_text(authorities + (TLS / "ca.pem").read_text())
    os.environ["SSL_CERT_FILE"] = str(TLS / "bundle.pem")

    source = files or HERE
    sys.path.insert(0, str(source / "scripts"))
    from freeze_imports import Config  # the version that is tested

    config = Config(source / "versioning.toml")
    if len(config.upstream) != 1:
        raise Failure(
            "The simulation needs exactly one [upstream.…] in versioning.toml"
        )
    upstream_name, upstream_config = next(iter(config.upstream.items()))

    repositories = []
    for role, published, folder, new_files in (
        ("profile", config, HERE, files),
        ("upstream", upstream_config, UPSTREAM_HERE, upstream_files),
    ):
        slug = re.sub(r"https://([\w-]+)\.github\.io/", r"\1/", published.pages)
        if files or not (folder / ".git").exists():
            clone_from_github(slug, SETUP / role)
            print(f"   {role:<9}{slug}, from GitHub")
        else:
            copy_working_tree(folder, SETUP / role)
            print(f"   {role:<9}{slug}, as it is on this computer")
        if new_files:
            shutil.copytree(new_files, SETUP / role, dirs_exist_ok=True)
            commit(SETUP / role, f"Copy {new_files.name}")
            print(f"            with the files of {new_files.parent.name}")
        names = list(published.files)
        repositories.append(create_repository(SETUP / role, slug, names))
    profile, upstream = repositories
    install = f"/opt/setup-uv/uv sync --dev --quiet --cache-dir {WORK / 'uv-cache'}"
    command(*install.split(), cwd=SETUP / "profile")
    if files:  # what the README of these files says
        python = str(SETUP / "profile/.venv/bin/python")
        pin = ("scripts/freeze_imports.py", "pin", upstream_name, upstream.latest())
        with profile.maintainer() as folder:
            command(python, *pin, cwd=folder)
            commit(folder, f"Pin {upstream_name}")
    return profile, upstream, config
