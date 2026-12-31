#!/usr/bin/env python3
"""Check a release before and after it is published.

The files of a release import each other by addresses that do not work until the release is published, and it must not
become `latest` before it is known to work. Hence two checks:

    verify_release.py offline v0.1.0rc6 --dir docs/schema
        Before publishing. Lets LinkML look up the new addresses in DIR, and compares the model it builds from there
        with the one it builds from the same files if they import each other as local files, as they do on main.

    verify_release.py online v0.1.0rc6
        After publishing, before `latest` is moved. Waits until the addresses deliver exactly the files of this release.
        Then uses them as another profile would: by address only, from a folder that contains no other schema.
"""

from __future__ import annotations

import argparse
import logging
import os
import sys
import tempfile
import time
from collections.abc import Callable
from concurrent.futures import ProcessPoolExecutor
from pathlib import Path

import yaml
from freeze_imports import (
    Config,
    SchemaFile,
    VersioningError,
    check_prefixes,
    fetch,
    follow_imports,
    import_map,
    importing_schema,
    pinned_versions,
    read_text,
    release_forms,
    write,
)
from linkml.generators.jsonldcontextgen import ContextGenerator
from linkml.generators.jsonldgen import JSONLDGenerator
from linkml.generators.jsonschemagen import JsonSchemaGenerator
from linkml.generators.owlgen import OwlSchemaGenerator
from linkml.generators.pydanticgen import PydanticGenerator
from linkml.generators.pythongen import PythonGenerator
from linkml.generators.shaclgen import ShaclGenerator
from linkml.generators.yamlgen import YAMLGenerator
from linkml_runtime.utils.schema_as_dict import schema_as_dict
from linkml_runtime.utils.schemaview import SchemaView

# LinkML has two ways of loading imports (SchemaLoader and SchemaView), and they do not accept the same schemas.
# This selection covers both of them.
GENERATORS = [
    YAMLGenerator,
    ContextGenerator,
    JSONLDGenerator,
    PythonGenerator,
    PydanticGenerator,
    JsonSchemaGenerator,
    ShaclGenerator,
    OwlSchemaGenerator,
]


def quiet() -> None:
    """LinkML reports a lot about schemas that are fine. What matters here is whether it can use them."""
    logging.captureWarnings(True)  # a filter does not help, LinkML removes it
    logging.disable(logging.CRITICAL)


def in_parallel(function: Callable, calls: list[tuple]) -> list:
    """Call a function once for each tuple of arguments, in several processes because LinkML is slow."""
    with ProcessPoolExecutor(min(4, os.cpu_count() or 1)) as pool:
        return list(pool.map(function, *zip(*calls, strict=True)))


# ----------------------------------------------------------------------------------------------------------------------
# Before publishing
# ----------------------------------------------------------------------------------------------------------------------


def incomplete_names(view: SchemaView) -> list[str]:
    """Names such as dcat:Dataset that LinkML cannot turn into a complete address, because it finds no such prefix."""
    names = set()
    for element in (*view.all_classes(), *view.all_slots(), *view.all_types()):
        for mappings in view.get_mappings(element, expand=True).values():
            names.update(mappings)
    for enum in view.all_enums().values():
        names.add(view.get_uri(enum, expand=True))
        meanings = [value.meaning for value in enum.permissible_values.values()]
        names.update(view.expand_curie(meaning) for meaning in meanings if meaning)
    return sorted(name for name in names if "://" not in name)


def load_model(
    path: Path, importmap: dict[str, str] | None = None
) -> tuple[list[str], dict, dict] | str:
    """The names in a schema that are incomplete, and its complete model as each of the two loaders sees it.

    Returns an error message if LinkML cannot load the schema.
    """
    quiet()
    try:
        loader = yaml.safe_load(
            YAMLGenerator(str(path), importmap=importmap, metadata=False).serialize()
        )
        view = SchemaView(str(path), importmap=importmap)
        names = incomplete_names(view)
        view.merge_imports()
    except Exception as error:
        # Usually a mistake in the schema. The message says in which line.
        return f"{type(error).__name__}: {error}"
    models = loader, schema_as_dict(view.schema)
    for model in models:
        for key in (
            "imports",
            "source_file",
            "source_file_date",
            "source_file_size",
            "generation_date",
        ):
            model.pop(key, None)
    return names, *models


def check_offline(config: Config, version: str, folder: Path) -> None:
    pinned_versions(config)
    texts = {name: read_text(path) for name, path in config.schema_files().items()}
    for name, text in release_forms(texts, config, version).items():
        if read_text(folder / f"{name}.yaml") != text:
            raise VersioningError(
                f"{folder / name}.yaml is not the release form of the file on main"
            )

    with tempfile.TemporaryDirectory() as temporary:
        local = Path(temporary)
        forms = release_forms(texts, config, version, local_imports=True)
        write(local, {f"{name}.yaml": text for name, text in forms.items()})
        importmap = import_map(config, version, folder)
        calls = [(folder / f"{name}.yaml", importmap) for name in texts]
        calls += [(local / f"{name}.yaml", None) for name in texts]
        models = in_parallel(load_model, calls)
    problems = []
    for name, released, expected in zip(
        texts, models[: len(texts)], models[len(texts) :], strict=True
    ):
        if isinstance(released, str):
            problems.append(f"{name}: LinkML cannot load this file alone. {released}")
        elif released != expected:
            problems.append(
                f"{name}: with imports by address, LinkML does not see the same model as with local files"
            )
        elif released[0]:
            problems.append(
                f"{name}: neither this file nor one that it imports declares the prefix of {', '.join(released[0])}"
            )
        else:
            print(
                f"  {name}: same model as with local files, and all names are complete"
            )
    if problems:
        raise VersioningError("\n".join(problems))


# ----------------------------------------------------------------------------------------------------------------------
# After publishing
# ----------------------------------------------------------------------------------------------------------------------


def delivers(url: str, expected: str) -> str:
    """Return an empty string if the URL delivers the expected text, otherwise what is wrong."""
    try:
        return "" if fetch(url) == expected else "delivers a different content"
    except OSError as error:
        return str(error)


def wait_until_published(
    config: Config, version: str, expected: dict[str, str], timeout: float, pause: float
) -> None:
    """Wait for GitHub Pages, which needs a few minutes and may deliver an older copy for ten minutes after a change."""
    deadline = time.monotonic() + timeout
    waiting = dict(expected)
    failures = dict.fromkeys(expected, 0)
    while True:
        problems = {}
        for name, text in list(waiting.items()):
            address = config.files[name].url(version)
            problem = delivers(f"{address}.yaml", text)
            if not problem:
                print(f"  online: {address}")
                del waiting[name]
                continue
            problems[name] = f"{address}.yaml: {problem}"
            if not delivers(f"{config.pages}/{version}/schema/{name}.yaml", text):
                failures[name] += 1
                problems[name] += (
                    "\n    GitHub Pages does deliver the file, so the redirect of its address is missing or wrong."
                )
        if not waiting:
            return
        if time.monotonic() > deadline or max(failures.values()) >= 3:
            raise VersioningError(
                "Not all addresses of this release work:\n  "
                + "\n  ".join(problems.values())
            )
        print(f"  waiting for {', '.join(waiting)}")
        time.sleep(pause)


def check_for_mixed_versions(schemas: dict[str, dict]) -> None:
    """Only one of LinkML's two loaders notices when a model is put together from two versions of the same schema."""
    seen: dict[str, str] = {}
    for address, schema in schemas.items():
        other = seen.setdefault(str(schema["id"]), address)
        if other != address:
            raise VersioningError(
                f"The release leads to two versions of the same schema:\n  {other}\n  {address}"
            )


def use_in_another_profile(file: SchemaFile, text: str, generator: type) -> str:
    """Run a generator on a new profile that extends a class of the release. Returns an error message or ''."""
    quiet()
    schema = yaml.safe_load(text)
    own_prefix = {"verify_release": "https://example.org/profile/"}
    profile = {
        "id": "https://example.org/profile",
        "name": "profile",
        # What docs/versioning.md tells others to do: copy all prefixes from the file that they import
        "prefixes": own_prefix | schema["prefixes"],
        "default_prefix": "verify_release",
        "imports": ["linkml:types", file.curie],
        "classes": {"Extension": {"is_a": next(iter(schema["classes"]))}},
    }
    with tempfile.TemporaryDirectory() as folder:
        path = Path(folder) / "profile.yaml"
        path.write_text(yaml.safe_dump(profile, sort_keys=False), encoding="utf-8")
        try:
            generator(str(path)).serialize()
        except Exception as error:
            # Whatever goes wrong here would also go wrong for a user of the release.
            return f"{type(error).__name__}: {error}"
    return ""


def check_online(config: Config, version: str, timeout: float, pause: float) -> None:
    pins = pinned_versions(config)
    texts = {name: read_text(path) for name, path in config.schema_files().items()}
    expected = release_forms(texts, config, version)

    print("Waiting until the addresses deliver this release")
    wait_until_published(config, version, expected, timeout, pause)

    print("Following all imports")
    schemas = follow_imports(importing_schema(config.files.values(), version))
    check_for_mixed_versions(schemas)
    check_prefixes(schemas)
    for address in schemas:
        print(f"  {address}")

    print("Using the release in another profile")
    calls = [
        (config.files[name], text, generator)
        for name, text in expected.items()
        for generator in GENERATORS
    ]
    results = in_parallel(use_in_another_profile, calls)
    problems = [
        f"{file.curie} with {generator.__name__}: {problem}"
        for (file, _, generator), problem in zip(calls, results, strict=True)
        if problem
    ]
    if problems:
        raise VersioningError(
            "The release cannot be used in another profile:\n  " + "\n  ".join(problems)
        )
    print(f"  {len(calls)} combinations of schema file and LinkML generator work")

    if "GITHUB_STEP_SUMMARY" in os.environ:
        with open(os.environ["GITHUB_STEP_SUMMARY"], "a", encoding="utf-8") as summary:
            print(f"### {version} works by its published addresses\n", file=summary)
            for upstream, pinned in pins.items():
                print(f"- fixed to {upstream} {pinned}", file=summary)
            for file in config.files.values():
                print(f"- `{file.url(version)}`", file=summary)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter
    )
    parser.add_argument(
        "--config",
        type=Path,
        help="default: versioning.toml in the root of the repository",
    )
    commands = parser.add_subparsers(dest="command", required=True)
    command = commands.add_parser("offline")
    command.add_argument("version")
    command.add_argument(
        "--dir",
        type=Path,
        required=True,
        help="folder with the release form of the schema files",
    )
    command = commands.add_parser("online")
    command.add_argument("version")
    command.add_argument(
        "--timeout", type=float, default=1200, help="seconds to wait for GitHub Pages"
    )
    command.add_argument(
        "--pause", type=float, default=15, help="seconds between two attempts"
    )
    args = parser.parse_args(argv)

    try:
        config = Config(args.config)
        if args.command == "offline":
            check_offline(config, args.version, args.dir)
        else:
            check_online(config, args.version, args.timeout, args.pause)
    except VersioningError as error:
        print(f"ERROR: {error}", file=sys.stderr)
        return 1
    print(f"{args.version}: all checks passed")
    return 0


if __name__ == "__main__":
    sys.exit(main())
