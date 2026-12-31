#!/usr/bin/env python3
"""Put versions into the prefixes and imports of the LinkML schemas in this repository.

In a release, the prefix of each schema file contains its version, and the files import each other by these prefixes:

    prefixes:
      dp-chem: https://w3id.org/nfdi-de/dcat-ap-plus/chemistry/v0.1.0rc6/
      dp-chem-entity: https://w3id.org/nfdi-de/dcat-ap-plus/chemistry/entity/v0.1.0rc6/
      dp: https://w3id.org/nfdi-de/dcat-ap-plus/v0.1.0rc5/
    imports:
      - linkml:types
      - dp:schema/dcat_ap_plus
      - dp-chem-entity:schema/chemical_entities_ap

So a prefix always stands for one version of one file, no matter whether it is used for an import or for a class.

On main, only the prefixes of the upstream profiles contain a version. The files of this repository import each other
as local files, so that they can be changed and tested together:

    prefixes:
      dp-chem: https://w3id.org/nfdi-de/dcat-ap-plus/chemistry/
      dp: https://w3id.org/nfdi-de/dcat-ap-plus/v0.1.0rc5/
    imports:
      - linkml:types
      - dp:schema/dcat_ap_plus
      - chemical_entities_ap

A file that imports another one by its prefix also has to declare all prefixes of that file, and of the files it leads
to. Without them, some LinkML generators cannot load it, and others silently write dcat:Dataset instead of the complete
address (https://github.com/linkml/linkml/issues/3933). `pin` and `release` add them.

The prefixes and addresses of the schema files are listed in versioning.toml.

Usage:
    freeze_imports.py show                          list all imports; fails if one of them is not pinned
    freeze_imports.py check-upstream dcat-ap-plus   is there a newer release than the pinned one?
    freeze_imports.py pin dcat-ap-plus v0.1.0rc6    change the pinned version in the schema files
    freeze_imports.py release v0.1.0rc6 --out DIR   write the release form of the schema files to DIR
    freeze_imports.py repair v0.1.0rc4 dcat-ap-plus=v0.1.0rc5 --dir DIR
                                                    fix the imports of files that were published without versions
"""

from __future__ import annotations

import argparse
import json
import re
import sys
import tomllib
import urllib.request
from collections.abc import Iterable
from dataclasses import dataclass
from pathlib import Path
from typing import TypeVar

import yaml
from packaging.version import Version

T = TypeVar("T")

OWN = "own"
# Versions that deliver something else after the next release
FLOATING = {"latest", "dev"}
# What LinkML asks for when it follows an import. The redirects of w3id.org depend on it.
LINKML_ACCEPT = "text/yaml, application/yaml;q=0.9"


class VersioningError(Exception):
    """Something a maintainer has to fix. The message says what."""


@dataclass(frozen=True)
class SchemaFile:
    """A schema file, as listed in versioning.toml."""

    name: str
    # OWN or the name of the upstream profile
    source: str
    prefix: str
    # With {version} in it, and without ".yaml" as LinkML expects it
    address: str

    @property
    def curie(self) -> str:
        """How other files import it, e.g. dp-chem:schema/chem_dcat_ap"""
        return f"{self.prefix}:{self.address.partition('{version}/')[2]}"

    def namespace(self, version: str) -> str:
        """What its prefix stands for in a version."""
        return f"{self.address.partition('{version}/')[0]}{version}/"

    def url(self, version: str) -> str:
        """The complete address of a version."""
        return self.address.replace("{version}", version)


@dataclass(frozen=True)
class Profile:
    """A repository with schema files."""

    # Its website, where mike publishes the versions
    pages: str
    files: dict[str, SchemaFile]

    @classmethod
    def read(cls, source: str, data: dict) -> Profile:
        files = {
            name: SchemaFile(name, source, **entry)
            for name, entry in data["files"].items()
        }
        return cls(data["pages"].rstrip("/"), files)


@dataclass(frozen=True)
class Import:
    """One entry of an `imports:` list."""

    # As written in the schema file
    text: str
    # None for linkml:*, which is part of LinkML itself
    file: SchemaFile | None = None
    # Version in the address, None if there is none
    version: str | None = None

    @property
    def is_own(self) -> bool:
        return self.file is not None and self.file.source == OWN

    @property
    def is_upstream(self) -> bool:
        return self.file is not None and self.file.source != OWN

    @property
    def is_local(self) -> bool:
        return self.is_own and ":" not in self.text

    @property
    def is_pinned(self) -> bool:
        return self.version is not None and self.version not in FLOATING


class Config:
    """The content of versioning.toml."""

    def __init__(self, path: Path | None = None):
        path = path or Path(__file__).resolve().parent.parent / "versioning.toml"
        data = tomllib.loads(path.read_text(encoding="utf-8"))
        self.schema_dir: Path = path.parent / data["schema_dir"]
        own = Profile.read(OWN, data)
        self.pages, self.files = own.pages, own.files
        # Files that are published as they are
        self.unversioned: list[str] = data.get("unversioned", [])
        self.upstream: dict[str, Profile] = {
            name: Profile.read(name, profile)
            for name, profile in data.get("upstream", {}).items()
        }

    def get_upstream(self, name: str) -> Profile:
        if name not in self.upstream:
            raise VersioningError(f"There is no [upstream.{name}] in versioning.toml")
        return self.upstream[name]

    def schema_files(self) -> dict[str, Path]:
        """All schema files of this repository that have a version, by name."""
        found = {path.stem for path in self.schema_dir.glob("*.yaml")}
        listed = {*self.files, *self.unversioned}
        if found != listed:
            raise VersioningError(
                f"The files in {self.schema_dir} and in versioning.toml differ: {', '.join(sorted(found ^ listed))}"
            )
        return {name: self.schema_dir / f"{name}.yaml" for name in self.files}

    def read_import(self, text: str, prefixes: dict[str, str]) -> Import:
        """Find out what an entry of an `imports:` list refers to, whether it is a file name, a CURIE or a URL."""
        if text.startswith("linkml:"):
            return Import(text)
        prefix, _, rest = text.partition(":")
        url = prefixes[prefix] + rest if prefix in prefixes else text
        name = re.split(r"[/:]", text)[-1]
        for files in (self.files, *(p.files for p in self.upstream.values())):
            if name in files:
                pattern = re.escape(files[name].address)
                pattern = pattern.replace(re.escape("{version}"), "([^/]+)")
                match = re.fullmatch(pattern, url, re.IGNORECASE)
                return Import(text, files[name], match[1] if match else None)
        raise VersioningError(f"The import '{text}' is not listed in versioning.toml")


def fetch(url: str) -> str:
    """Download a file the way LinkML does."""
    request = urllib.request.Request(url, headers={"Accept": LINKML_ACCEPT})
    try:
        with urllib.request.urlopen(request, timeout=30) as response:
            return response.read().decode("utf-8")
    except OSError as error:
        error.add_note(f"Address: {url}")
        raise


# ----------------------------------------------------------------------------------------------------------------------
# Reading and changing schema files
# ----------------------------------------------------------------------------------------------------------------------


def read_text(path: Path) -> str:
    return path.read_bytes().decode("utf-8").replace("\r\n", "\n")


def read_imports(text: str, config: Config) -> list[Import]:
    schema = yaml.safe_load(text)
    prefixes = {name: str(url) for name, url in schema.get("prefixes", {}).items()}
    return [config.read_import(entry, prefixes) for entry in schema.get("imports", [])]


def edit_schema(text: str, imports: dict[str, str], prefixes: dict[str, str]) -> str:
    """Replace entries of `imports:` and set prefixes. All other characters stay as they are, comments included.

    New prefixes are added below the ones that are set, or at the end of the list if there are only new ones.
    """
    lines, block, end, last_set, new = text.split("\n"), "", 0, 0, dict(prefixes)
    for number, line in enumerate(lines):
        if match := re.match(r"(\w+):", line):  # a top-level key
            block = match[1]
            if block == "prefixes":
                end = number
        elif block == "imports" and (
            match := re.match(r"""(\s*-\s+['"]?)([^\s'"#]+)(.*)""", line)
        ):
            lines[number] = match[1] + imports.get(match[2], match[2]) + match[3]
        elif block == "prefixes" and (
            match := re.match(r"""(\s+([^\s:]+):\s+['"]?)([^\s'"]+)(.*)""", line)
        ):
            end = number
            if match[2] in new:
                lines[number] = match[1] + new.pop(match[2]) + match[4]
                last_set = number
    below = (last_set or end) + 1
    # PyYAML adds quotes where they are needed, as for http://nmrML.org/nmrCV#NMR:
    lines[below:below] = [
        "  " + yaml.safe_dump({name: value}, width=1000).strip()
        for name, value in new.items()
    ]
    result = "\n".join(lines)

    # The lines above edit text, so make sure that this changed what it should in the schema, and nothing else.
    expected = yaml.safe_load(text)
    expected["imports"] = [imports.get(i, i) for i in expected.get("imports", [])]
    expected["prefixes"] = expected.get("prefixes", {}) | prefixes
    if yaml.safe_load(result) != expected:
        raise VersioningError(
            f"The prefixes and imports of {expected.get('name')} could not be changed. "
            "Write them as plain lists, with one entry per line."
        )
    return result


def set_version(text: str, version: str) -> str:
    """Write the version into the schema. Files without a `version:` get one, so that LinkML notices mixed versions."""
    line = f'version: "{version.removeprefix("v")}"'
    text, found = re.subn(
        r"""(?m)^version:\s*(?:"[^"\n]*"|'[^'\n]*'|[^\s#]+)""", line, text, count=1
    )
    return text if found else re.sub(r"(?m)^(id:.*)$", rf"\1\n{line}", text, count=1)


# ----------------------------------------------------------------------------------------------------------------------
# Following imports
# ----------------------------------------------------------------------------------------------------------------------


def follow_imports(
    schema: dict, texts: dict[str, str] | None = None
) -> dict[str, dict]:
    """All schemas that a schema leads to, by address.

    `texts` has the content of addresses that are not online yet. What is downloaded is added to it.
    """
    texts = {} if texts is None else texts
    found: dict[str, dict] = {}
    todo = [schema]
    while todo:
        schema = todo.pop()
        for entry in schema.get("imports", []):
            prefix, _, rest = entry.partition(":")
            if prefix == "linkml" or rest.startswith("//"):
                address = entry
            elif prefix in schema["prefixes"]:
                address = schema["prefixes"][prefix] + rest
            else:
                raise VersioningError(
                    f"{schema['name']} imports '{entry}', which nobody else can resolve"
                )
            if address in found:
                continue
            if address not in texts and prefix == "linkml":
                # Imported here because it is not installed where only the published versions are checked
                from linkml_runtime import LINKML_PATHS

                texts[address] = read_text(LINKML_PATHS[rest])
            elif address not in texts:
                texts[address] = fetch(f"{address}.yaml")
            found[address] = yaml.safe_load(texts[address])
            todo.append(found[address])
    return found


def check_prefixes(schemas: dict[str, dict]) -> None:
    """Make sure that each prefix stands for the same in all schemas.

    LinkML checks this in only some of its generators. Others, such as gen-shacl and gen-pydantic, silently use what the
    file declares that they start with, and so may load another version than the one that is imported.
    """
    seen: dict[str, tuple[str, str]] = {}
    for name, schema in schemas.items():
        for prefix, value in schema.get("prefixes", {}).items():
            other_name, other = seen.setdefault(prefix, (name, value))
            if value != other:
                raise VersioningError(
                    f"The prefix '{prefix}' has to be the same everywhere. It is"
                    f"\n  {other} in {other_name}, but\n  {value} in {name}"
                )


def import_prefixes(schemas: dict[str, dict]) -> dict[str, str]:
    """The prefixes that some schemas use for imports. These are the ones that contain a version."""
    result = {}
    for schema in schemas.values():
        for entry in schema.get("imports", []):
            prefix = entry.partition(":")[0]
            if prefix != "linkml" and prefix in schema["prefixes"]:
                result[prefix] = schema["prefixes"][prefix]
    return result


def used_prefixes(schema: dict, declared: dict[str, str]) -> dict[str, str]:
    """Those of the declared prefixes that occur anywhere in a schema."""
    names = {*re.findall(r"([\w.-]+):", json.dumps(schema, default=str))}
    names.add(schema.get("default_prefix"))
    return {name: value for name, value in declared.items() if name in names}


def add_prefixes(text: str, schemas: dict[str, dict]) -> str:
    """Declare all prefixes that are used in the schemas that a file leads to."""
    needed = {}
    for schema in schemas.values():
        needed |= used_prefixes(schema, schema.get("prefixes", {}))
    return add_missing(edit_schema(text, {}, import_prefixes(schemas)), needed)


def add_missing(text: str, prefixes: dict[str, str]) -> str:
    declared = yaml.safe_load(text).get("prefixes", {})
    return edit_schema(
        text, {}, {p: v for p, v in prefixes.items() if p not in declared}
    )


def share_prefixes(texts: dict[T, str]) -> dict[T, str]:
    """Declare what a file uses, but only another file of the same repository declares.

    This goes unnoticed as long as they are used together, and is missing as soon as somebody uses that file alone.
    """
    schemas = {key: yaml.safe_load(text) for key, text in texts.items()}
    declared = {}
    for schema in schemas.values():
        declared |= schema.get("prefixes", {})
    return {
        key: add_missing(text, used_prefixes(schemas[key], declared))
        for key, text in texts.items()
    }


def importing_schema(files: Iterable[SchemaFile], version: str) -> dict:
    """A schema that imports a version of some files, and does nothing else."""
    return {
        "name": "importing_schema",
        "prefixes": {file.prefix: file.namespace(version) for file in files},
        "imports": [file.curie for file in files],
    }


# ----------------------------------------------------------------------------------------------------------------------
# Commands
# ----------------------------------------------------------------------------------------------------------------------


def pinned_versions(config: Config) -> dict[str, str]:
    """The version that main pins each upstream profile to. Fails if main is not in the expected form."""
    pins: dict[str, set[str]] = {}
    problems = []
    for name, path in config.schema_files().items():
        for imp in read_imports(read_text(path), config):
            if imp.is_own and not imp.is_local:
                problems.append(
                    f"{name}: '{imp.text}' belongs to this repository, import it as '{imp.file.name}'"
                )
            elif imp.is_upstream and not imp.is_pinned:
                problems.append(
                    f"{name}: '{imp.text}' has no fixed version, run: freeze_imports.py pin {imp.file.source} VERSION"
                )
            elif imp.is_upstream:
                pins.setdefault(imp.file.source, set()).add(imp.version)
    problems += [
        f"{source} is pinned to several versions: {sorted(v)}"
        for source, v in pins.items()
        if len(v) > 1
    ]
    if problems:
        raise VersioningError("\n".join(problems))
    return {source: versions.pop() for source, versions in pins.items()}


def pin(config: Config, upstream: str, version: str) -> list[Path]:
    """Change the version of an upstream profile in the schema files. Returns the files that changed."""
    profile = config.get_upstream(upstream)
    originals = {
        path: path.read_bytes().decode("utf-8")
        for path in config.schema_files().values()
    }
    texts = {path: text.replace("\r\n", "\n") for path, text in originals.items()}
    texts = share_prefixes(texts)
    imports = {
        path: {
            imp.text: imp.file
            for imp in read_imports(text, config)
            if imp.is_upstream and imp.file.source == upstream
        }
        for path, text in texts.items()
    }
    files = {file.name: file for used in imports.values() for file in used.values()}
    start = importing_schema(files.values(), version)
    schemas = {"this repository": start} | follow_imports(start)
    # All of them change together, even if a file does not use each of them for an import
    versions = {file.prefix: file.namespace(version) for file in profile.files.values()}
    versions |= import_prefixes(schemas)

    changed = []
    for path, text in texts.items():
        declared = yaml.safe_load(text).get("prefixes", {})
        curies = {entry: file.curie for entry, file in imports[path].items()}
        same = {name: versions[name] for name in versions if name in declared}
        text = edit_schema(text, curies, same)
        texts[path] = text = add_prefixes(text, schemas) if curies else text
        if "\r\n" in originals[path]:
            text = text.replace("\n", "\r\n")
        if text != originals[path]:
            path.write_bytes(text.encode("utf-8"))
            changed.append(path)
    # After changing the files, so that a pull request can show the problem.
    check_prefixes({p.name: yaml.safe_load(t) for p, t in texts.items()} | schemas)
    return changed


def release_forms(
    texts: dict[str, str], config: Config, version: str, local_imports: bool = False
) -> dict[str, str]:
    """The schema files as they are published: with versions in the prefixes, and importing each other by them.

    With `local_imports`, the files still import each other as local files. LinkML makes the same of both forms, and can
    use this one before the release is online.
    """
    forms = {}
    for name, text in texts.items():
        declared = yaml.safe_load(text)["prefixes"]
        own = [file for file in config.files.values() if file.prefix in declared]
        prefixes = {file.prefix: file.namespace(version) for file in own}
        imports = {}
        for imp in read_imports(text, config):
            if imp.file:
                imports[imp.text] = imp.file.curie
                fixed = version if imp.is_own else imp.version
                prefixes[imp.file.prefix] = imp.file.namespace(fixed)
        forms[name] = set_version(edit_schema(text, imports, prefixes), version)
    forms = with_all_prefixes(forms, config, version)
    if local_imports:
        names = {file.curie: file.name for file in config.files.values()}
        forms = {name: edit_schema(text, names, {}) for name, text in forms.items()}
    return forms


def repaired_forms(
    texts: dict[str, str], config: Config, version: str, upstream: dict[str, str]
) -> dict[str, str]:
    """Files that were published without versions in their imports, changed so that each import is a complete address.

    Their own prefixes stay as they are, because they are part of addresses that have been published.
    """
    forms = {}
    for name, text in share_prefixes(texts).items():
        imports = {}
        for imp in read_imports(text, config):
            if imp.is_own:
                imports[imp.text] = imp.file.url(version)
            elif imp.is_upstream:
                fixed = imp.version if imp.is_pinned else upstream.get(imp.file.source)
                if not fixed:
                    raise VersioningError(
                        f"{name}: '{imp.text}' has no fixed version, add {imp.file.source}=VERSION to the command"
                    )
                imports[imp.text] = imp.file.url(fixed)
        forms[name] = set_version(edit_schema(text, imports, {}), version)
    return with_all_prefixes(forms, config, version)


def with_all_prefixes(
    forms: dict[str, str], config: Config, version: str
) -> dict[str, str]:
    """Declare all prefixes that are needed, in files that are not online yet."""
    by_address = {config.files[name].url(version): forms[name] for name in forms}
    result = {}
    for name, text in forms.items():
        schema = yaml.safe_load(text)
        schemas = {name: schema} | follow_imports(schema, by_address)
        check_prefixes(schemas)
        result[name] = add_prefixes(text, schemas)
    return result


def import_map(config: Config, version: str, folder: Path) -> dict[str, str]:
    """Tell LinkML to read the files of a release from a folder instead of their addresses."""
    return {
        file.url(version): str(folder.resolve() / name)
        for name, file in config.files.items()
    }


def latest_release(pages: str) -> str:
    """The version that `latest` points to, according to the versions.json that mike maintains."""
    for entry in json.loads(fetch(f"{pages}/versions.json")):
        if "latest" in entry["aliases"]:
            return entry["version"]
    raise VersioningError(
        f"{pages}/versions.json has no version with the alias 'latest'"
    )


def show(config: Config) -> None:
    for name, path in config.schema_files().items():
        print(f"{name}.yaml")
        for imp in read_imports(read_text(path), config):
            meaning = "part of LinkML"
            if imp.file:
                version = imp.version or "without version"
                meaning = (
                    "local file" if imp.is_local else f"{imp.file.source} {version}"
                )
            print(f"    {imp.text:<40} {meaning}")
    pinned_versions(config)


def write(folder: Path, files: dict[str, str]) -> None:
    folder.mkdir(parents=True, exist_ok=True)
    for name, text in files.items():
        (folder / name).write_bytes(text.encode("utf-8"))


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
    commands.add_parser("show")
    command = commands.add_parser("check-upstream")
    command.add_argument("upstream")
    command = commands.add_parser("pin")
    command.add_argument("upstream")
    command.add_argument("version")
    command = commands.add_parser("release")
    command.add_argument("version")
    command.add_argument("--out", type=Path, required=True, metavar="DIR")
    command.add_argument(
        "--local-imports",
        action="store_true",
        help="let the files import each other as local files, to generate other formats from them",
    )
    command = commands.add_parser("repair")
    command.add_argument("version")
    command.add_argument("upstream", nargs="*", metavar="UPSTREAM=VERSION")
    command.add_argument(
        "--dir", type=Path, required=True, help="folder with the published files"
    )
    args = parser.parse_args(argv)

    try:
        config = Config(args.config)
        if args.command == "show":
            show(config)
        elif args.command == "check-upstream":
            latest = latest_release(config.get_upstream(args.upstream).pages)
            pinned = pinned_versions(config)[args.upstream]
            update = str(Version(latest) > Version(pinned)).lower()
            print(f"pinned={pinned}\nlatest={latest}\nupdate={update}")
        elif args.command == "pin":
            for path in pin(config, args.upstream, args.version):
                print(f"changed: {path.name}")
            print(f"{args.upstream} is now pinned to {args.version}")
        elif args.command == "release":
            pinned_versions(config)
            texts = {name: read_text(p) for name, p in config.schema_files().items()}
            forms = release_forms(texts, config, args.version, args.local_imports)
            for name in config.unversioned:
                forms[name] = read_text(config.schema_dir / f"{name}.yaml")
            write(args.out, {f"{name}.yaml": text for name, text in forms.items()})
            for name, file in config.files.items():
                print(f"{args.out / name}.yaml -> {file.url(args.version)}")
        elif args.command == "repair":
            upstream = dict(entry.split("=", 1) for entry in args.upstream)
            paths = {name: args.dir / f"{name}.yaml" for name in config.files}
            texts = {name: read_text(p) for name, p in paths.items() if p.is_file()}
            forms = repaired_forms(texts, config, args.version, upstream)
            write(args.dir, {f"{name}.yaml": text for name, text in forms.items()})
    except VersioningError as error:
        print(f"ERROR: {error}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
