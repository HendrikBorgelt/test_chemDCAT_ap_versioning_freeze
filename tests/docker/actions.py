"""Runs the workflows of a simulated repository.

The workflow files are executed as they are. Only what GitHub itself provides is replaced:
the actions behind `uses:` by a few lines in this file, and the GitHub CLI by gh.py.
"""

from __future__ import annotations

import contextlib
import itertools
import json
import re
import shutil
import subprocess
import time
from collections.abc import Callable
from pathlib import Path
from typing import Any

import yaml
from expressions import fill_in, holds
from github import LOGS, RUNS, TLS, WORK, Failure, Repository, command

# How GitHub starts bash. Without `shell: bash`, it does not notice an error in the first
# part of a pipe.
SHELLS = {None: ["-e"], "bash": ["--noprofile", "--norc", "-eo", "pipefail"]}

run_numbers = itertools.count(1)


def as_list(value: Any) -> list:
    if value is None:
        return []
    return value if isinstance(value, list) else [value]


def matches(pattern: str, name: str) -> bool:
    """Whether a branch or tag fits to a filter of `on:`."""
    regex = ""
    for part in re.findall(r"\*\*|\[[^\]]*\]|.", pattern):
        if part in ("*", "**"):
            regex += "[^/]*" if part == "*" else ".*"
        elif part[0] in "[?+":  # ? and + refer to the character before
            regex += part
        else:
            regex += re.escape(part)
    return re.fullmatch(regex, name) is not None


def is_started_by(workflow: dict[str, Any], event: str, ref: str) -> bool:
    on = workflow["on"]
    if not isinstance(on, dict):
        return event in as_list(on)
    if event != "push" or not on.get("push"):
        return event in on
    _, kind, name = ref.split("/", 2)
    patterns = on["push"].get("tags" if kind == "tags" else "branches", [])
    return any(matches(pattern, name) for pattern in patterns)


class Run:
    """One run of a workflow. `results` says how its jobs ended."""

    def __init__(
        self,
        repository: Repository,
        file: str,
        event: str,
        ref: str = "refs/heads/main",
    ):
        self.repository, self.file, self.event, self.ref = repository, file, event, ref
        self.sha = repository.git("rev-parse", f"{ref}^{{commit}}")
        text = repository.git("show", f"{ref}:.github/workflows/{file}")
        # The base loader leaves "on" and "true" as they are written.
        self.workflow = yaml.load(text, Loader=yaml.BaseLoader)
        if not is_started_by(self.workflow, event, ref):
            raise Failure(f"{repository.slug}: {file} ignores {event} of {ref}")
        self.number = next(run_numbers)
        name = f"{self.number:02}-{Path(file).stem}"
        self.folder, self.logs = RUNS / name, LOGS / name
        self.results: dict[str, str] = {}

    @property
    def github(self) -> dict[str, str]:
        """The context `github`."""
        _, kind, name = self.ref.split("/", 2)
        return {
            "event_name": self.event,
            "ref": self.ref,
            "ref_name": name,
            "ref_type": "tag" if kind == "tags" else "branch",
            "repository": self.repository.slug,
            "run_id": str(self.number),
            "server_url": "https://github.com",
            "sha": self.sha,
            "token": "simulated-token",
        }

    def start(self, after: dict[str, Callable[[], None]] | None = None) -> Run:
        """Run the jobs that have no result yet. `after` maps jobs to checks."""
        for name, job in self.workflow["jobs"].items():
            if name in self.results:
                continue
            self.results[name] = Job(self, name, job).run()
            if after and name in after:
                after[name]()
        return self

    def rerun_failed_jobs(self) -> Run:
        """Like the button on GitHub: jobs skipped because of a failure run, too."""
        done = {name for name, result in self.results.items() if result == "success"}
        self.results = dict.fromkeys(done, "success")
        return self.start()

    def log(self, job: str, step: str = "") -> str:
        """What a job has written, or only the steps with these words in their name."""
        files = sorted((self.logs / job).glob(f"*{step}*.log"))
        return "\n".join(file.read_text(errors="replace") for file in files)

    def expect(self, **expected: str) -> Run:
        """Check how the jobs ended, by default that none has failed."""
        for name, result in self.results.items():
            wanted = expected.get(name.replace("-", "_"))
            if result != wanted if wanted else result == "failure":
                end = "\n".join(self.log(name).splitlines()[-60:])
                raise Failure(f"{self.file}: {name} is a {result}\n{end}")
        return self


class Job:
    def __init__(self, run: Run, name: str, job: dict[str, Any]):
        self.of, self.name, self.job = run, name, job
        self.folder, self.logs = run.folder / name, run.logs / name
        self.workspace = self.folder / "workspace"
        self.permissions = job.get("permissions") or run.workflow.get("permissions")
        if not isinstance(self.permissions, dict):
            self.permissions = {}
        self.path = ["/usr/local/bin", "/usr/bin", "/bin"]
        self.env: dict[str, str] = {}
        self.contexts: dict[str, Any] = {"github": run.github, "env": self.env}
        self.failed = False

    def functions(self) -> dict[str, Callable[[], bool]]:
        return {
            "success": lambda: not self.failed,
            "failure": lambda: self.failed,
            "always": lambda: True,
            "cancelled": lambda: False,
        }

    def fill_in(self, text: str) -> str:
        return fill_in(text, self.contexts, self.functions())

    def holds(self, condition: str | None) -> bool:
        return holds(condition, self.contexts, self.functions())

    def run(self) -> str:
        needs = [self.of.results[need] for need in as_list(self.job.get("needs"))]
        self.failed = any(result != "success" for result in needs)
        if not self.holds(self.job.get("if")):
            return "skipped"
        self.failed = False
        group = self.fill_in((self.job.get("concurrency") or {}).get("group", ""))
        groups = self.of.repository.groups
        with groups[group] if group else contextlib.nullcontext():
            return self.run_steps()

    def run_steps(self) -> str:
        start = time.monotonic()
        for folder in (self.folder, self.logs):
            shutil.rmtree(folder, ignore_errors=True)
            folder.mkdir(parents=True)
        (self.folder / "home").mkdir()
        self.workspace.mkdir()
        for scope in (self.of.workflow, self.job):
            for name, value in (scope.get("env") or {}).items():
                self.env[name] = self.fill_in(value)
        steps = self.job["steps"]
        nothing = {"outputs": {}, "outcome": None, "conclusion": None}
        self.contexts["steps"] = {s["id"]: nothing for s in steps if "id" in s}
        for number, step in enumerate(steps, 1):
            self.run_step(number, step)
        result = "failure" if self.failed else "success"
        seconds = time.monotonic() - start
        print(f"      {self.of.file}: {self.name} {result} in {seconds:.0f} s")
        if not self.failed:
            shutil.rmtree(self.workspace)
        return result

    def run_step(self, number: int, step: dict[str, Any]) -> None:
        record = {"outputs": {}, "outcome": "skipped", "conclusion": "skipped"}
        if "id" in step:
            self.contexts["steps"][step["id"]] = record
        env = {k: self.fill_in(v) for k, v in (step.get("env") or {}).items()}
        self.contexts["env"] = self.env | env
        if self.holds(step.get("if")):
            if "uses" in step:
                options = (step.get("with") or {}).items()
                self.use(step["uses"], {k: self.fill_in(v) for k, v in options})
                outcome = "success"
            else:
                name = re.sub(r"\W+", "-", step["name"].lower()).strip("-")
                log = self.logs / f"{number:02}-{name}.log"
                outcome = self.execute(step, env, log, record["outputs"])
            tolerated = step.get("continue-on-error") == "true"
            record["outcome"] = outcome
            record["conclusion"] = "success" if tolerated else outcome
            self.failed = self.failed or record["conclusion"] == "failure"
        self.contexts["env"] = self.env

    def execute(
        self,
        step: dict[str, Any],
        env: dict[str, str],
        log: Path,
        outputs: dict[str, str],
    ) -> str:
        """Run the script of a step."""
        script = self.folder / "script.sh"
        script.write_text(self.fill_in(step["run"]))
        shell = step.get("shell")
        for scope in (self.job, self.of.workflow):
            shell = shell or scope.get("defaults", {}).get("run", {}).get("shell")

        files = ("GITHUB_OUTPUT", "GITHUB_ENV", "GITHUB_STEP_SUMMARY")
        for name in files:
            (self.folder / name).write_text("")
        context = self.of.github
        del context["token"]  # only available as ${{ github.token }}
        complete_env = {
            "PATH": ":".join(self.path),
            "HOME": str(self.folder / "home"),
            "LANG": "C.UTF-8",
            "CI": "true",
            "GITHUB_ACTIONS": "true",
            "GITHUB_WORKSPACE": str(self.workspace),
            **{f"GITHUB_{name.upper()}": value for name, value in context.items()},
            **{name: str(self.folder / name) for name in files},
            # Not on GitHub: the cache that setup-uv would restore, the certificates of
            # the simulated websites, and what gh.py has to know
            "UV_CACHE_DIR": str(WORK / "uv-cache"),
            "UV_PYTHON_PREFERENCE": "only-system",
            "SSL_CERT_FILE": str(TLS / "bundle.pem"),
            "SIMULATED_PERMISSIONS": json.dumps(self.permissions),
            **self.env,
            **env,
        }
        # With `timeout`, the step ends together with all programs that it has started.
        limit = ("timeout", f"{step.get('timeout-minutes', 360)}m")
        with open(log, "w") as output:
            process = subprocess.run(
                [*limit, "bash", *SHELLS[shell], str(script)],
                cwd=self.workspace,
                env=complete_env,
                stdout=output,
                stderr=subprocess.STDOUT,
            )
        outputs.update(self.read_values("GITHUB_OUTPUT"))
        self.env.update(self.read_values("GITHUB_ENV"))
        return "failure" if process.returncode else "success"

    def read_values(self, file: str) -> dict[str, str]:
        values = {}
        for line in (self.folder / file).read_text().splitlines():
            name, separator, value = line.partition("=")
            if not separator or not re.fullmatch(r"[\w-]+", name):
                raise Failure(f"GitHub cannot read this line in {file}: {line!r}")
            values[name] = value
        return values

    def use(self, action: str, options: dict[str, str]) -> None:
        name = action.partition("@")[0]
        if name == "actions/checkout":
            self.check_out(options)
        elif name == "astral-sh/setup-uv":
            self.path[:0] = [f"{self.folder}/home/.local/bin", "/opt/setup-uv"]
            self.env["UV_PYTHON"] = options.get("python-version", "")
        elif name == "actions/upload-artifact":
            source = self.workspace / options["path"]
            shutil.copytree(source, self.folder / "artifacts" / options["name"])
        elif name != "actions/setup-python":
            raise Failure(f"{self.of.file}: the action {name} is not simulated")

    def check_out(self, options: dict[str, str]) -> None:
        def git(*args: str) -> None:
            command("git", *args, cwd=self.workspace)

        ref = self.of.ref
        _, kind, name = ref.split("/", 2)
        local = ref if kind == "tags" else f"refs/remotes/origin/{name}"
        git("init", "--quiet")
        git("remote", "add", "origin", f"file://{self.of.repository.path}")
        if options.get("fetch-depth") == "0":
            branches = "+refs/heads/*:refs/remotes/origin/*"
            git("fetch", "--quiet", "origin", branches, "+refs/tags/*:refs/tags/*")
        else:
            only = ("--no-tags", "--depth=1")
            git("fetch", "--quiet", *only, "origin", f"+{ref}:{local}")
        if kind == "tags":
            git("checkout", "--quiet", ref)
        else:
            git("checkout", "--quiet", "-B", name, self.of.sha)
            git("branch", "--quiet", f"--set-upstream-to=origin/{name}")
        may_push = self.permissions.get("contents") == "write"
        if not may_push or options.get("persist-credentials") == "false":
            git("remote", "set-url", "--push", "origin", "file:///permission-denied")
