"""Plays through releases of this profile and of the upstream profile that it builds on.

  1. This profile publishes a version with the upstream version that it is pinned to.
  2. The upstream profile publishes a version, and `latest` moves to it.
  3. The daily check of this profile notices it and opens a pull request that pins it.
  4. The pull request is merged. Then the upstream profile publishes a version that does
     not fit to this profile. This does not change what was published in step 1.
  5. The daily check opens a pull request that says that the tests fail. This profile
     publishes a version all the same: it is tested from local files, put online without
     being shown, used by its addresses, and becomes `latest` only after that. At first
     the redirect of one address is missing, to see that `latest` stays where it is until
     this works.
  6. Another profile imports this version, and gets the upstream version that it was
     tested with. It cannot use another one by mistake.
  7. The weekly check notices when an imported version disappears, and when it is back.
  8. A maintenance release of an older version does not become `latest`.

Usage: chain.py [--files FOLDER [--upstream-files FOLDER]]

  --files FOLDER            Start from the main branches of both repositories on GitHub,
                            and copy the files of this folder over the one of this
                            profile. Without it, this repository is used as it is on this
                            computer.
  --upstream-files FOLDER   Files to copy over the repository of the upstream profile, from
                            a folder in UPSTREAM_REPO.
"""

from __future__ import annotations

import argparse
import json
import re
import subprocess
import sys
import time
import urllib.request
import zipfile
from collections.abc import Callable, Iterable
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from typing import TYPE_CHECKING

import yaml
from actions import Run
from github import BLOCKED, LOGS, Failure, Repository, commit
from preparation import HERE, SETUP, UPSTREAM_HERE, prepare

if TYPE_CHECKING:
    from freeze_imports import SchemaFile

START = time.monotonic()
NEW_CLASS = "AddedByTheSimulation"  # only in the new versions of the upstream profile
DAILY, WEEKLY = "handle-upstream-release.yaml", "check-schema-compatibility.yaml"
RELEASE, PACKAGE = "deploy-docs.yaml", "pypi-publish.yaml"


def step(text: str) -> None:
    minutes, seconds = divmod(int(time.monotonic() - START), 60)
    print(f"\n[{minutes}:{seconds:02}] {text}")


def check(condition: object, text: str, log: str = "") -> None:
    if not condition:
        end = "\n".join(log.splitlines()[-40:])
        raise Failure(f"NOT TRUE: {text}\n{end}")
    print(f"   ok  {text}")


def next_version(version: str) -> str:
    """v1.2.3 -> v1.2.4 and v1.2.3rc4 -> v1.2.3rc5"""
    return re.sub(r"\d+$", lambda number: str(int(number[0]) + 1), version)


def download(url: str) -> str:
    """Download a schema file like LinkML. w3id.org does not answer to other requests."""
    headers = {"Accept": "text/yaml, application/yaml;q=0.9"}
    request = urllib.request.Request(url, headers=headers)
    with urllib.request.urlopen(request, timeout=30) as answer:
        return answer.read().decode()


def load(schema: Path) -> list[str] | str:
    """Load a schema with all its imports. Returns the names of its classes, or the error."""
    script = (
        "import json, logging, sys; logging.disable(logging.CRITICAL)\n"
        "from linkml.utils.schemaloader import SchemaLoader\n"
        "schema = SchemaLoader(sys.argv[1], mergeimports=True).resolve()\n"
        "print(json.dumps(list(schema.classes)))\n"
    )
    python = SETUP / "profile/.venv/bin/python"
    result = subprocess.run(
        [python, "-c", script, schema],
        cwd=schema.parent,
        capture_output=True,
        text=True,
    )
    if result.returncode:
        return result.stderr.strip().splitlines()[-1]
    return json.loads(result.stdout)


class Chain:
    def __init__(self, files: Path | None, upstream_files: Path | None):
        step("Preparation")
        self.profile, self.upstream, self.config = prepare(files, upstream_files)
        self.name = self.profile.slug.split("/")[1]
        self.upstream_name, upstream = next(iter(self.config.upstream.items()))
        self.upstream_file = next(iter(upstream.files.values()))
        self.main_file, *_, self.last_file = self.config.files.values()
        self.schema_dir = self.config.schema_dir.relative_to(files or HERE)

        self.old = self.profile.latest()  # imports whatever is the latest version
        self.first = next_version(self.old)
        self.second = next_version(self.first)
        self.pinned_first = self.upstream.latest()
        self.compatible = next_version(self.pinned_first)
        self.incompatible = next_version(self.compatible)
        self.pool = ThreadPoolExecutor()
        pinned = ", ".join(map(str, self.pinned("refs/heads/main")))
        print(
            f"   {self.name} is at {self.old}, main imports {self.upstream_name} {pinned}"
        )
        check(pinned == self.pinned_first, "this is the latest version")

    def play(self) -> None:
        first = self.pool.submit(self.profile_publishes_the_first_version)
        self.upstream_publishes_a_compatible_version()
        self.daily_check_opens_a_pull_request()
        first.result()
        self.upstream_publishes_an_incompatible_version()
        self.profile_publishes_the_second_version()
        self.another_profile_uses_the_version()
        self.weekly_check_notices_what_is_missing()
        self.maintenance_release_does_not_become_latest()
        step("Everything works as intended")

    # ----------------------------------------------------------------------------------
    # The steps
    # ----------------------------------------------------------------------------------

    def profile_publishes_the_first_version(self) -> None:
        about = f"{self.first}, with {self.upstream_name} {self.pinned_first}"
        step(f"1. {self.name} publishes {about} (meanwhile, the next steps start)")
        self.release(self.profile, self.first).expect()
        check(self.profile.latest() == self.first, f"1. latest is {self.first}")
        self.profile.wait_until_online()
        self.classes_of_first = self.use_by_address(self.first)
        works = isinstance(self.classes_of_first, list)
        check(works, f"1. it works by its address: {self.main_file.url(self.first)}")
        self.check_pages(self.profile, [*self.config.files.values()], self.first)

    def upstream_publishes_a_compatible_version(self) -> None:
        step(f"2. {self.upstream_name} publishes {self.compatible}, with a new class")
        definition = f"classes:\n  {NEW_CLASS}:\n    description: A new class\n"
        self.change_upstream(r"^classes:\n", definition)
        self.upstream_release(self.compatible, NEW_CLASS)
        self.check_pages(self.upstream, [self.upstream_file], self.compatible)
        self.check_package(self.upstream, self.compatible, [self.upstream_file.name])

    def daily_check_opens_a_pull_request(self) -> None:
        step(f"3. The daily check of {self.name}")
        self.old_before = self.pool.submit(self.use_copies, self.old)
        run = Run(self.profile, DAILY, "schedule").start().expect()
        check(len(self.profile.pull_requests) == 1, "a pull request is open")
        pull_request = self.profile.pull_requests[0]
        branch = f"refs/heads/{pull_request['head']}"
        check(
            self.pinned(branch) == {self.compatible},
            f'"{pull_request["title"]}" pins this version',
        )
        files = ("--", self.schema_dir.as_posix())
        diff = self.profile.git("diff", "--unified=0", "main", branch, *files)
        # Each installation of the package changes the line `version:`.
        removed = set(re.findall(r"^-(?!--|version:)(.*)", diff, flags=re.MULTILINE))
        added = set(re.findall(r"^\+(?!\+\+|version:)(.*)", diff, flags=re.MULTILINE))
        prefix = f"  {self.upstream_file.prefix}: "
        old = prefix + self.upstream_file.namespace(self.pinned_first)
        new = prefix + self.upstream_file.namespace(self.compatible)
        others = added - {new}
        check(
            removed == {old} and new in added,
            f"in the schema files, the prefix {self.upstream_file.prefix} has changed",
            diff,
        )
        check(
            all(re.fullmatch(r"  [\w.-]+: \S+", line) for line in others),
            f"nothing else has, except for {len(others)} prefixes that are new",
            diff,
        )
        names = self.profile.git("diff", "--name-only", "main", branch).splitlines()
        others = [name for name in names if not name.startswith(("project/", "src/"))]
        check(not others, "all other changes are in generated files")
        works = "All tests pass" in pull_request["body"]
        log = run.log("pin-new-release", "new-release")  # of `just pin` and `just test`
        check(works, "it says that all tests pass", log)
        Run(self.profile, DAILY, "schedule").start().expect()
        check(
            len(self.profile.pull_requests) == 1, "the next day, there is no second one"
        )

    def upstream_publishes_an_incompatible_version(self) -> None:
        self.renamed = self.class_to_rename()
        step(
            f"4. The pull request is merged, and {self.upstream_name} publishes "
            f"{self.incompatible}, where {self.renamed} has a new name"
        )
        before = self.old_before.result()
        works = isinstance(before, list)
        check(works, f"until now, {self.old} works with copies of all its files")
        self.profile.merge(self.profile.pull_requests[0])
        website = self.pool.submit(Run(self.profile, RELEASE, "push").start)
        name = rf"(?<![\w:/#]){self.renamed}(?!\w)"
        self.change_upstream(name, f"{self.renamed}WithNewName")
        self.upstream_release(self.incompatible, f"{self.renamed}WithNewName")
        website.result().expect()
        after = self.use_copies(self.old)
        if after == before:
            print(f"       {self.old} still works in the same way")
        else:
            problem = after if isinstance(after, str) else "it has other classes"
            print(f"       This has changed {self.old}: {problem}")
        unchanged = self.use_by_address(self.first) == self.classes_of_first
        check(unchanged, f"it has not changed {self.first}")

    def profile_publishes_the_second_version(self) -> None:
        step(
            f"5. {self.name} publishes {self.second}, "
            f"while the daily check looks at {self.incompatible}"
        )
        pinned = self.pinned("refs/heads/main")
        check(pinned == {self.compatible}, f"main imports {self.compatible}")
        daily = self.pool.submit(Run(self.profile, DAILY, "schedule").start)

        address = self.last_file.url(self.second)
        has_redirect = not address.startswith(self.config.pages)
        if has_redirect:
            BLOCKED.write_text(address)
            print(f"   Nothing answers at {address} yet")
        checks = {"build-docs": self.check_that_second_version_is_hidden}
        run = self.release(self.profile, self.second, after=checks)
        if has_redirect:
            run.expect(verify_release="failure", promote_release="skipped")
            self.check_that_second_version_is_hidden()
            log = run.log("verify-release")
            named = re.search(rf"{self.last_file.name}.*\n.*redirect", log)
            check(named, "the log says which redirect is missing")
            check(self.issue_states() == ["open"], "an issue tells the maintainers")
            BLOCKED.write_text("")
            print("   The redirect works now, and somebody runs the failed jobs again")
            run.rerun_failed_jobs()
            check(self.issue_states() == ["closed"], "the issue is closed")
        run.expect()
        shown = not self.profile.is_hidden(self.second)
        done = shown and self.profile.latest() == self.second
        check(done, f"{self.second} is in the version menu, and it is latest")
        self.check_package(self.profile, self.second, self.config.files)
        daily.result().expect()
        body = self.profile.pull_requests[-1]["body"]
        check("tests fail" in body, f"the request for {self.incompatible}: tests fail")

    def another_profile_uses_the_version(self) -> None:
        step(f"6. Another profile imports {self.main_file.url(self.second)}")
        self.profile.wait_until_online()
        classes = self.use_by_address(self.second)
        if isinstance(classes, str):
            raise Failure(classes)
        check(True, "it works without a copy of any file")
        check(
            NEW_CLASS in classes and self.renamed in classes,
            f"it contains {self.upstream_name} {self.compatible}, "
            f"not {self.incompatible}",
        )
        other = self.upstream_file.namespace(self.incompatible)
        error = self.use_by_address(self.second, {self.upstream_file.prefix: other})
        check(
            f"Prefix: {self.upstream_file.prefix} mismatch" in error,
            f"with {self.upstream_file.prefix} at {self.incompatible}, LinkML refuses it",
        )

    def weekly_check_notices_what_is_missing(self) -> None:
        step("7. The weekly check")
        Run(self.profile, WEEKLY, "schedule").start().expect()
        page = self.profile.git("show", "gh-pages:compatibility.html")
        for version, fixed_to in (
            (self.first, self.pinned_first),
            (self.second, self.compatible),
        ):
            row = re.search(rf'.*href="{version}/".*', page)[0]
            check(
                ">fixed<" in row and fixed_to in row,
                f"{version} is listed as fixed to {self.upstream_name} {fixed_to}",
            )
        BLOCKED.write_text(self.upstream_file.url(self.compatible))
        Run(self.profile, WEEKLY, "schedule").start().expect()
        is_open = self.issue_states()[-1:] == ["open"]
        check(is_open, f"an issue is opened when {self.compatible} disappears")
        BLOCKED.write_text("")
        Run(self.profile, WEEKLY, "schedule").start().expect()
        check(self.issue_states()[-1] == "closed", "it is closed when it is back")

    def maintenance_release_does_not_become_latest(self) -> None:
        version = "v0.0.1"
        step(f"8. A maintenance release of an older version, {version}")
        # Only the last job is of interest, so put the version online by hand.
        entry = {"version": version, "title": version, "aliases": []}
        with self.profile.maintainer("gh-pages") as folder:
            path = folder / "versions.json"
            entries = json.loads(path.read_text())
            entries.append({**entry, "properties": {"hidden": True}})
            path.write_text(json.dumps(entries))
            commit(folder, "Prepare")
        done = {"build-docs": "success", "verify-release": "success"}
        self.release(self.profile, version, done=done).expect()
        check(not self.profile.is_hidden(version), "it is in the version menu")
        still = self.profile.latest() == self.second
        check(still, f"latest is still {self.second}")

    # ----------------------------------------------------------------------------------
    # What the steps have in common
    # ----------------------------------------------------------------------------------

    def pinned(self, ref: str) -> set[str | None]:
        """The versions of the upstream profile that the schema files import."""
        versions = set()
        for name in self.config.files:
            path = f"{self.schema_dir.as_posix()}/{name}.yaml"
            schema = yaml.safe_load(self.profile.git("show", f"{ref}:{path}"))
            for entry in schema["imports"]:
                found = self.config.read_import(entry, schema["prefixes"])
                if found.is_upstream:
                    versions.add(found.version)
        return versions

    def release(
        self,
        repository: Repository,
        version: str,
        after: dict[str, Callable[[], None]] | None = None,
        done: dict[str, str] | None = None,
    ) -> Run:
        """Push a version tag. `done` are the results of jobs that do not have to run."""
        repository.git("tag", version, "refs/heads/main")
        run = Run(repository, RELEASE, "push", f"refs/tags/{version}")
        run.results.update(done or {})
        return run.start(after)

    def upstream_release(self, version: str, content: str) -> None:
        self.release(self.upstream, version).expect()
        self.upstream.wait_until_online()
        file = self.upstream_file
        delivered = download(f"{file.url('latest')}.yaml")
        moved = self.upstream.latest() == version and content in delivered
        check(moved, f"latest of {self.upstream_name} is {version}")
        prefix = yaml.safe_load(delivered)["prefixes"].get(file.prefix)
        is_fixed = prefix == file.namespace(version)
        check(is_fixed, f"its prefix {file.prefix} has this version", str(prefix))

    def check_pages(
        self, repository: Repository, files: list[SchemaFile], version: str
    ) -> None:
        """LinkML describes each class in Markdown, and MkDocs makes a page of it."""
        # LinkML shows the prefix of the main file for the classes of all files.
        addresses = [f'href="{file.namespace(version)}' for file in files]
        raw, without_version = [], []
        for file in files:
            path = f"{version}/schema/{file.name}.yaml"
            schema = yaml.safe_load(repository.git("show", f"gh-pages:{path}"))
            for name, content in schema["classes"].items():
                path = f"{version}/elements/classes/{name}/index.html"
                page = repository.git("show", f"gh-pages:{path}")
                if "<h2" not in page or 'markdown="1"' in page:
                    raw.append(name)
                # A class with a term from another vocabulary shows the one of this term.
                has_version = any(address in page for address in addresses)
                if "class_uri" not in content and not has_version:
                    without_version.append(name)
        website = f"website of {repository.slug.split('/')[1]} {version}"
        check(not raw, f"{website}: no class page shows raw Markdown", ", ".join(raw))
        others = ", ".join(without_version)
        check(not others, f"{website}: all own addresses have this version", others)

    def check_package(
        self, repository: Repository, version: str, names: Iterable[str]
    ) -> None:
        """Build the Python package, if there is a workflow for it. It is not uploaded."""
        files = repository.git("ls-tree", "-r", "--name-only", "main").splitlines()
        if f".github/workflows/{PACKAGE}" not in files:
            return
        run = Run(repository, PACKAGE, "push", f"refs/tags/{version}")
        run.results["pypi-publish"] = "success"
        run.start().expect()
        artifacts = run.folder / "build/artifacts/distribution-files"
        wheel = next(artifacts.glob("*.whl"))
        number = version.removeprefix("v")
        check(f"-{number}-" in wheel.name, f"the Python package is {wheel.name}")
        with zipfile.ZipFile(wheel) as package:
            content = {Path(n).name: package.read(n) for n in package.namelist()}
        for name in names:
            published = repository.git("show", f"gh-pages:{version}/schema/{name}.yaml")
            schemas = yaml.safe_load(published), yaml.safe_load(content[f"{name}.yaml"])
            check(
                schemas[0]["prefixes"] == schemas[1]["prefixes"]
                and schemas[0]["version"] == schemas[1]["version"] == number,
                f"{name}.yaml in it has the same prefixes as on the website",
            )
        models = b"".join(text for file, text in content.items() if file[-3:] == ".py")
        addresses = f"/{version}/'".encode()
        check(
            addresses in models, "its Python classes have addresses with this version"
        )

    def change_upstream(self, pattern: str, replacement: str) -> None:
        with self.upstream.maintainer() as folder:
            path = next(folder.glob(f"src/*/schema/{self.upstream_file.name}.yaml"))
            old = path.read_text()
            new = re.sub(pattern, replacement, old, flags=re.MULTILINE)
            if new == old:
                raise Failure(f"{pattern} does not occur in {path}")
            path.write_text(new)
            commit(folder, "Change the schema")

    def class_to_rename(self) -> str:
        """A class that this profile builds on, and that is rarely used upstream."""
        definitions = {}
        for name in self.config.files:
            path = SETUP / "profile" / self.schema_dir / f"{name}.yaml"
            definitions.update(yaml.safe_load(path.read_text())["classes"])
        parents = {definition.get("is_a") for definition in definitions.values()}
        path = next(SETUP.glob(f"upstream/src/*/schema/{self.upstream_file.name}.yaml"))
        words = re.findall(r"\w+", path.read_text())
        candidates = sorted(parents - set(definitions) - {None})
        return min(candidates, key=words.count)

    def use_copies(self, version: str) -> list[str] | str:
        """Use a version whose files import each other as local files."""
        folder = SETUP / f"copies-of-{version}"
        folder.mkdir(exist_ok=True)
        for name in self.config.files:
            url = f"{self.config.pages}/{version}/schema/{name}.yaml"
            (folder / f"{name}.yaml").write_text(download(url))
        return load(folder / f"{self.main_file.name}.yaml")

    def use_by_address(
        self, version: str, prefixes: dict[str, str] | None = None
    ) -> list[str] | str:
        """Use a version as docs/versioning.md says, with a copy of all its prefixes."""
        released = yaml.safe_load(download(f"{self.main_file.url(version)}.yaml"))
        schema = {
            "id": "https://example.org/another-profile",
            "name": "another_profile",
            "prefixes": released["prefixes"] | (prefixes or {}),
            "imports": [
                "linkml:types",
                self.upstream_file.curie,
                self.main_file.curie,
            ],
        }
        path = SETUP / "another-profile/another_profile.yaml"
        path.parent.mkdir(exist_ok=True)
        path.write_text(yaml.safe_dump(schema))
        return load(path)

    def check_that_second_version_is_hidden(self) -> None:
        is_hidden = self.profile.is_hidden(self.second)
        hidden = is_hidden and self.profile.latest() == self.first
        text = f"{self.second} is online but hidden, latest is still {self.first}"
        check(hidden, text)

    def issue_states(self) -> list[str]:
        return [issue["state"] for issue in self.profile.issues]


if __name__ == "__main__":
    parser = argparse.ArgumentParser(
        description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter
    )
    parser.add_argument("--files", type=Path, metavar="FOLDER")
    parser.add_argument("--upstream-files", type=Path, metavar="FOLDER")
    arguments = parser.parse_args()
    try:
        Chain(
            arguments.files and HERE / arguments.files,
            arguments.upstream_files and UPSTREAM_HERE / arguments.upstream_files,
        ).play()
    except Failure as failure:
        print(f"\n{failure}\n\nThe chain is broken. {LOGS} contains all logs.")
        sys.exit(1)
