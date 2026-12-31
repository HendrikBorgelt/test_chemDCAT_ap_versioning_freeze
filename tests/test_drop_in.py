"""The files for the real repository must be the ones that are tested here.

This belongs to the test repository only. To copy the files again after a change:

    python tests/test_drop_in.py
"""

import shutil
import tomllib
from pathlib import Path

ROOT = Path(__file__).parent.parent
DROP_IN = ROOT / "for_direct_implementation_at_chemdcat_ap/copy_to_repo_root"

# Files and complete folders. versioning.toml is missing, it has other addresses there.
PARTS = [
    ".github/workflows/check-schema-compatibility.yaml",
    ".github/workflows/deploy-docs.yaml",
    ".github/workflows/handle-upstream-release.yaml",
    "docs/versioning.md",
    "project.justfile",
    "scripts",
    "tests/docker",
    "tests/test_versioning.py",
]


def read(folder: Path) -> dict[str, str]:
    """All of these files in one of the two places, by name."""
    files = [
        file
        for part in PARTS
        for file in (folder / part, *(folder / part).rglob("*"))
        if file.is_file() and "__pycache__" not in file.parts
    ]
    return {f.relative_to(folder).as_posix(): f.read_text("utf-8") for f in files}


def test_files_are_the_same():
    here, copies = read(ROOT), read(DROP_IN)
    names = here.keys() | copies.keys()
    different = sorted(name for name in names if here.get(name) != copies.get(name))
    assert not different, "to copy them again, run: python tests/test_drop_in.py"


def test_only_the_addresses_differ():
    here = tomllib.loads((ROOT / "versioning.toml").read_text("utf-8"))
    real = tomllib.loads((DROP_IN / "versioning.toml").read_text("utf-8"))
    assert real["files"].keys() == here["files"].keys()
    assert real["upstream"].keys() == here["upstream"].keys()
    pairs = [(here["files"], real["files"])]
    for name, upstream in here["upstream"].items():
        pairs.append((upstream["files"], real["upstream"][name]["files"]))
    namespaces = set()
    for files_here, files_there in pairs:
        for name, file in files_there.items():
            assert file["prefix"] == files_here[name]["prefix"]
            namespace, _, path = file["address"].partition("{version}/")
            assert path == files_here[name]["address"].partition("{version}/")[2]
            assert namespace.startswith("https://w3id.org/nfdi-de/dcat-ap-plus/")
            assert namespace not in namespaces, "each file has an address of its own"
            namespaces.add(namespace)


if __name__ == "__main__":
    for part in PARTS:
        shutil.rmtree(DROP_IN / part, ignore_errors=True)
    for name, text in read(ROOT).items():
        (DROP_IN / name).parent.mkdir(parents=True, exist_ok=True)
        (DROP_IN / name).write_text(text, "utf-8", newline="\n")
