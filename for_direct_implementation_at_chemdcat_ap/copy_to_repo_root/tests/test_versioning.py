"""Tests for the scripts that put versions into prefixes and imports, and that check releases.

They only need a web server on localhost. Only the last test of the first section downloads the pinned upstream profile.
"""

import http.server
import json
import logging
import sys
import threading
import urllib.error
from pathlib import Path

import pytest
import yaml
from linkml.generators.yamlgen import YAMLGenerator
from linkml_runtime.utils.schemaview import SchemaView

sys.path.insert(0, str(Path(__file__).parent.parent / "scripts"))

import check_compatibility  # noqa: E402
import freeze_imports  # noqa: E402
import verify_release  # noqa: E402
from freeze_imports import Config, VersioningError, pin, pinned_versions  # noqa: E402
from should_update_latest import becomes_latest  # noqa: E402

# The upstream profile, as released
BASE = """\
---
id: https://w3id.org/example/base
name: base
version: "1.0.0"
prefixes:
  linkml: https://w3id.org/linkml/
  base: {web}/base/v1.0.0/
  ex: "http://example.org/ex#:"  # not valid without the quotes, like NMR in chem-dcat-ap
  unused: http://example.org/unused/
default_prefix: base
imports:
  - linkml:types
classes:
  Dataset:
    class_uri: ex:Dataset
    slots:
      - title
slots:
  title:
    range: string
"""

# This profile, on main and before its first import is pinned
PROFILE = """\
---
id: https://w3id.org/example/profile/
version: "0.0.0"  # Managed by dynamic-versioning. Don't change this line!
name: profile
prefixes:
  linkml: https://w3id.org/linkml/
  # has no version on main
  profile: {web}/profile/
  base: {web}/base/  # changed by freeze_imports.py
  sio: http://semanticscience.org/resource/SIO_
default_prefix: profile
default_range: string
imports:
  - linkml:types
  # the profile that this one extends
  - base:latest/schema/base
  - samples
classes:
  SampleDataset:
    is_a: Dataset
    slots:
      - sample
slots:
  sample:
    range: Sample
"""

# Uses the prefix sio, but does not declare it
SAMPLES = """\
id: https://w3id.org/example/profile/samples/
name: samples
prefixes:
  linkml: https://w3id.org/linkml/
  samples: {web}/profile/samples/
default_prefix: samples
imports:
- linkml:types
- '{web}/base/latest/schema/base'
classes:
  Sample:
    is_a: Dataset
    class_uri: sio:001050
"""

VERSIONING = """\
schema_dir = "src"
pages = "{web}/profile"
[files.profile]
prefix = "profile"
address = "{web}/profile/{{version}}/schema/profile"
[files.samples]
prefix = "samples"
address = "{web}/profile/samples/{{version}}/schema/samples"
[upstream.base]
pages = "{web}/base"
[upstream.base.files.base]
prefix = "base"
address = "{web}/base/{{version}}/schema/base"
"""

# The configuration of another profile that builds on this one
VERSIONING_ON_TOP = """\
schema_dir = "src"
pages = "{web}/top"
[files.top]
prefix = "top"
address = "{web}/top/{{version}}/schema/top"
[upstream.profile]
pages = "{web}/profile"
[upstream.profile.files.profile]
prefix = "profile"
address = "{web}/profile/{{version}}/schema/profile"
[upstream.profile.files.samples]
prefix = "samples"
address = "{web}/profile/samples/{{version}}/schema/samples"
[upstream.base]
pages = "{web}/base"
[upstream.base.files.base]
prefix = "base"
address = "{web}/base/{{version}}/schema/base"
"""


@pytest.fixture
def web(tmp_path):
    """A web server on localhost that stands in for w3id.org and GitHub Pages. Returns its URL and its folder."""

    class Handler(http.server.SimpleHTTPRequestHandler):
        def __init__(self, *args):
            super().__init__(*args, directory=tmp_path / "web")

        def translate_path(self, path):
            # What w3id.org does: each file has an address of its own, but all of them are on the same website.
            return super().translate_path(
                path.replace("/profile/samples/", "/profile/")
            )

        def log_message(self, *args):
            pass

    (tmp_path / "web").mkdir()
    server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    yield f"http://127.0.0.1:{server.server_port}", tmp_path / "web"
    server.shutdown()
    server.server_close()


@pytest.fixture(autouse=True)
def in_this_process(monkeypatch):
    """Starting other processes takes longer than the small schemas used here."""
    monkeypatch.setattr(
        verify_release,
        "in_parallel",
        lambda function, calls: [function(*call) for call in calls],
    )
    yield
    logging.captureWarnings(False)
    logging.disable(logging.NOTSET)


@pytest.fixture
def repo(tmp_path, web):
    """A repository with two schema files. The upstream profile is released as v1.0.0 and v1.1.0."""
    url, folder = web
    for version, content in (
        ("v1.0.0", "1.0.0"),
        ("v1.1.0", "1.1.0"),
        ("latest", "1.1.0"),
    ):
        text = BASE.format(web=url).replace("1.0.0", content)
        write(folder / f"base/{version}/schema/base.yaml", text)
    write(folder / "base/versions.json", versions(("v1.1.0", "latest"), ("v1.0.0",)))
    write(tmp_path / "repo/versioning.toml", VERSIONING.format(web=url))
    write(tmp_path / "repo/src/profile.yaml", PROFILE.format(web=url))
    write(tmp_path / "repo/src/samples.yaml", SAMPLES.format(web=url))
    return Config(tmp_path / "repo/versioning.toml")


@pytest.fixture
def run(tmp_path):
    """Run one of the scripts for this repository. Returns its exit code."""

    def run(script, *args):
        config = str(tmp_path / "repo/versioning.toml")
        return script.main(["--config", config, *map(str, args)])

    return run


@pytest.fixture
def publish(run, web):
    """What the release workflow does: write the release form and put it online under its version number."""

    def publish(version):
        out = web[1] / f"profile/{version}/schema"
        assert run(freeze_imports, "release", version, "--out", out) == 0
        return out

    return publish


def read(path):
    return path.read_bytes().decode()


def write(path, text):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(text.encode())


def edit(path, old, new):
    """Replace a text in a file, which must be there. Returns the original content."""
    original = read(path)
    assert old in original
    write(path, original.replace(old, new))
    return original


def versions(*entries):
    return json.dumps(
        [{"version": e[0], "title": e[0], "aliases": list(e[1:])} for e in entries]
    )


# ----------------------------------------------------------------------------------------------------------------------
# This repository
# ----------------------------------------------------------------------------------------------------------------------


def test_schemas_of_this_repository_are_pinned():
    assert set(pinned_versions(Config())) == set(Config().upstream)


@pytest.mark.parametrize("name", Config().files)
def test_schemas_of_this_repository_declare_all_prefixes(name):
    """If a name is listed here, declare its prefix in the file that uses it, or run `just pin` again."""
    view = SchemaView(str(Config().schema_files()[name]))
    assert verify_release.incomplete_names(view) == []


# ----------------------------------------------------------------------------------------------------------------------
# Pinning an upstream profile on main
# ----------------------------------------------------------------------------------------------------------------------


@pytest.mark.parametrize("entry", ["base:latest/schema/base", "base:schema/base"])
def test_imports_without_a_version_are_not_accepted_on_main(repo, entry):
    pin(repo, "base", "v1.0.0")
    path = repo.schema_dir / "profile.yaml"
    edit(path, "/base/v1.0.0/", "/base/")
    edit(path, "base:schema/base", entry)
    with pytest.raises(
        VersioningError, match=f"profile: '{entry}' has no fixed version"
    ):
        pinned_versions(repo)


def test_pin_changes_only_prefixes_and_imports(repo, web):
    url = web[0]
    pin(repo, "base", "v1.0.0")
    assert pinned_versions(repo) == {"base": "v1.0.0"}
    # Used in what is imported. `unused` is declared there as well, but nobody needs it.
    added = (
        "  ex: 'http://example.org/ex#:'\n"
        "  xsd: http://www.w3.org/2001/XMLSchema#\n"
        "  shex: http://www.w3.org/ns/shex#\n"
        "  schema: http://schema.org/\n"
    )

    expected = PROFILE.format(web=url)
    for old, new in (
        ("/base/  # changed", "/base/v1.0.0/  # changed"),
        ("base:latest/schema/base", "base:schema/base"),
        ("SIO_\n", "SIO_\n" + added),
    ):
        expected = expected.replace(old, new)
    assert read(repo.schema_dir / "profile.yaml") == expected

    # Only the other file declares `sio`.
    added = (
        "  sio: http://semanticscience.org/resource/SIO_\n"
        f"  base: {url}/base/v1.0.0/\n{added}"
    )
    expected = SAMPLES.format(web=url)
    for old, new in (
        (f"'{url}/base/latest/schema/base'", "'base:schema/base'"),
        ("/samples/\ndefault", f"/samples/\n{added}default"),
    ):
        expected = expected.replace(old, new)
    assert read(repo.schema_dir / "samples.yaml") == expected


def test_pin_to_the_next_version_changes_nothing_else(repo):
    pin(repo, "base", "v1.0.0")
    before = {path: read(path) for path in repo.schema_dir.iterdir()}
    assert pin(repo, "base", "v1.0.0") == []
    assert set(pin(repo, "base", "v1.1.0")) == before.keys()
    for path, text in before.items():
        assert read(path) == text.replace("/v1.0.0/", "/v1.1.0/")


def test_pin_sets_all_versions_in_a_profile_on_top_of_this_one(
    repo, web, publish, tmp_path
):
    """CoreMeta4Cat gets the dcat-ap-plus version that chem-dcat-ap was tested with, even if it imports both."""
    url = web[0]
    pin(repo, "base", "v1.0.0")
    publish("v0.2.0")
    write(tmp_path / "top/versioning.toml", VERSIONING_ON_TOP.format(web=url))
    schema = {
        "id": "https://w3id.org/example/top",
        "name": "top",
        "prefixes": {
            "linkml": "https://w3id.org/linkml/",
            "top": f"{url}/top/",
            "profile": f"{url}/profile/v0.1.0/",
            "base": f"{url}/base/v1.1.0/",
        },
        "default_prefix": "top",
        "imports": ["linkml:types", "base:schema/base", "profile:schema/profile"],
        "classes": {"TopDataset": {"is_a": "SampleDataset"}},
    }
    path = tmp_path / "top/src/top.yaml"
    write(path, yaml.safe_dump(schema, sort_keys=False))
    top = Config(tmp_path / "top/versioning.toml")
    pin(top, "profile", "v0.2.0")
    assert pinned_versions(top) == {"base": "v1.0.0", "profile": "v0.2.0"}
    prefixes = yaml.safe_load(read(path))["prefixes"]
    assert prefixes["samples"] == f"{url}/profile/samples/v0.2.0/"
    YAMLGenerator(str(path)).serialize()
    assert verify_release.incomplete_names(SchemaView(str(path))) == []


def test_pin_keeps_windows_line_endings(repo):
    path = repo.schema_dir / "profile.yaml"
    path.write_bytes(path.read_bytes().replace(b"\n", b"\r\n"))
    pin(repo, "base", "v1.0.0")
    assert path.read_bytes().count(b"\r\n") == path.read_bytes().count(b"\n") > 0


def test_pin_shows_a_prefix_that_does_not_fit(repo, web, run, capsys):
    """An upstream profile that does not put its version into its prefix, like dcat-ap-plus up to v0.1.0rc5."""
    edit(web[1] / "base/v1.1.0/schema/base.yaml", "/base/v1.1.0/", "/base/")
    assert run(freeze_imports, "pin", "base", "v1.1.0") == 1
    assert "The prefix 'base' has to be the same everywhere" in capsys.readouterr().err
    assert pinned_versions(repo) == {"base": "v1.1.0"}, "for the pull request"


def test_different_pins_are_noticed(repo):
    pin(repo, "base", "v1.0.0")
    edit(repo.schema_dir / "samples.yaml", "v1.0.0", "v1.1.0")
    with pytest.raises(VersioningError, match="several versions"):
        pinned_versions(repo)


def test_unknown_imports_and_files_are_noticed(repo, tmp_path):
    path = repo.schema_dir / "samples.yaml"
    original = edit(path, "- linkml:types", "- linkml:types\n- other")
    with pytest.raises(VersioningError, match="'other' is not listed"):
        pinned_versions(repo)
    write(path, original)
    pin(repo, "base", "v1.0.0")
    write(repo.schema_dir / "new.yaml", "id: https://example.org/new\nname: new\n")
    with pytest.raises(VersioningError, match="differ: new"):
        pinned_versions(repo)
    config = tmp_path / "repo/versioning.toml"
    write(config, 'unversioned = ["new"]\n' + read(config))
    assert pinned_versions(Config(config)) == {"base": "v1.0.0"}


@pytest.mark.parametrize(
    ("pinned", "update"),
    [("v1.0.0", "true"), ("v1.1.0", "false"), ("v1.2.0rc1", "false")],
)
def test_check_upstream(repo, web, run, capsys, pinned, update):
    pin(repo, "base", "v1.0.0")
    for path in repo.schema_dir.iterdir():
        edit(path, "/v1.0.0/", f"/{pinned}/")
    assert run(freeze_imports, "check-upstream", "base") == 0
    expected = f"pinned={pinned}\nlatest=v1.1.0\nupdate={update}\n"
    assert capsys.readouterr().out == expected


def test_unknown_upstream_profile_is_noticed(repo, run, capsys):
    for command in (["check-upstream", "other"], ["pin", "other", "v1.0.0"]):
        assert run(freeze_imports, *command) == 1
        assert "no [upstream.other]" in capsys.readouterr().err


# ----------------------------------------------------------------------------------------------------------------------
# Releasing
# ----------------------------------------------------------------------------------------------------------------------


def test_release_has_versions_in_all_prefixes(repo, web, publish):
    url = web[0]
    pin(repo, "base", "v1.0.0")
    before = {path.name: read(path) for path in repo.schema_dir.iterdir()}
    out = publish("v0.2.0rc1")

    expected = before["profile.yaml"]
    for old, new in (
        ('version: "0.0.0"', 'version: "0.2.0rc1"'),
        (f"{url}/profile/\n", f"{url}/profile/v0.2.0rc1/\n"),
        (
            "  # changed by freeze_imports.py\n",
            "  # changed by freeze_imports.py\n"
            f"  samples: {url}/profile/samples/v0.2.0rc1/\n",
        ),
        ("- samples", "- samples:schema/samples"),
    ):
        assert old in expected
        expected = expected.replace(old, new)
    assert read(out / "profile.yaml") == expected

    expected = before["samples.yaml"]
    for old, new in (
        ("name: samples", 'version: "0.2.0rc1"\nname: samples'),
        ("/profile/samples/\n  sio", "/profile/samples/v0.2.0rc1/\n  sio"),
    ):
        assert old in expected
        expected = expected.replace(old, new)
    assert read(out / "samples.yaml") == expected

    after = {path.name: read(path) for path in repo.schema_dir.iterdir()}
    assert after == before, "a release must not change the schema files"


def test_addresses_of_classes_contain_the_version(repo, web, publish):
    pin(repo, "base", "v1.0.0")
    view = SchemaView(str(publish("v0.2.0") / "profile.yaml"))
    addresses = {name: view.get_uri(name, expand=True) for name in view.all_classes()}
    assert addresses == {
        "Dataset": "http://example.org/ex#:Dataset",
        "Sample": "http://semanticscience.org/resource/SIO_001050",
        "SampleDataset": f"{web[0]}/profile/v0.2.0/SampleDataset",
    }


def test_release_with_local_imports(repo, web, run, tmp_path):
    pin(repo, "base", "v1.0.0")
    out = tmp_path / "out"
    assert (
        run(freeze_imports, "release", "v0.2.0", "--out", out, "--local-imports") == 0
    )
    schema = yaml.safe_load(read(out / "profile.yaml"))
    assert schema["imports"] == ["linkml:types", "base:schema/base", "samples"]
    assert schema["prefixes"]["samples"] == f"{web[0]}/profile/samples/v0.2.0/"
    YAMLGenerator(str(out / "profile.yaml")).serialize()  # although nothing is online


def test_release_refuses_latest(repo, run, tmp_path, capsys):
    assert run(freeze_imports, "release", "v0.2.0", "--out", tmp_path / "out") == 1
    assert "no fixed version" in capsys.readouterr().err
    assert not (tmp_path / "out").exists()


def test_files_without_a_version_are_released_as_they_are(repo, run, tmp_path):
    """dcat-ap-plus has such a file, dcat_ap_linkml.yaml."""
    pin(repo, "base", "v1.0.0")
    config, text = tmp_path / "repo/versioning.toml", 'id: x\nname: new\nversion: "1"\n'
    write(config, 'unversioned = ["new"]\n' + read(config))
    write(repo.schema_dir / "new.yaml", text)
    assert run(freeze_imports, "release", "v0.2.0", "--out", tmp_path / "out") == 0
    assert read(tmp_path / "out/new.yaml") == text


def test_old_releases_can_be_repaired(repo, web, run):
    """Their prefixes stay as they are, because they are part of addresses that have been published."""
    url, folder = web
    edit(folder / "base/v1.0.0/schema/base.yaml", "/base/v1.0.0/", "/base/")
    old = folder / "profile/v0.1.0/schema"
    for path in repo.schema_dir.iterdir():
        write(old / path.name, read(path))
    assert run(freeze_imports, "repair", "v0.1.0", "base=v1.0.0", "--dir", old) == 0
    schema = yaml.safe_load(read(old / "profile.yaml"))
    assert schema["version"] == "0.1.0"
    assert schema["imports"] == [
        "linkml:types",
        f"{url}/base/v1.0.0/schema/base",
        f"{url}/profile/samples/v0.1.0/schema/samples",
    ]
    assert schema["prefixes"]["profile"] == f"{url}/profile/"
    assert schema["prefixes"]["base"] == f"{url}/base/"
    view = SchemaView(str(old / "profile.yaml"))
    assert verify_release.incomplete_names(view) == []


def test_offline_check_works_before_the_release_is_online(repo, run, tmp_path, capsys):
    pin(repo, "base", "v1.0.0")
    out = tmp_path / "out"
    assert run(freeze_imports, "release", "v0.2.0", "--out", out) == 0
    assert run(verify_release, "offline", "v0.2.0", "--dir", out) == 0
    # a later build step that copies the files of main over the release form
    write(out / "samples.yaml", read(repo.schema_dir / "samples.yaml"))
    assert run(verify_release, "offline", "v0.2.0", "--dir", out) == 1
    assert "is not the release form" in capsys.readouterr().err


def test_offline_check_names_what_has_no_prefix(repo, run, tmp_path, capsys):
    pin(repo, "base", "v1.0.0")
    edit(repo.schema_dir / "samples.yaml", "sio:001050", "chmo:0000001")
    assert run(freeze_imports, "release", "v0.2.0", "--out", tmp_path / "out") == 0
    assert run(verify_release, "offline", "v0.2.0", "--dir", tmp_path / "out") == 1
    assert "declares the prefix of chmo:0000001" in capsys.readouterr().err


def test_offline_check_names_what_a_file_does_not_import(repo, run, tmp_path, capsys):
    """A slot of another file is only missing if somebody imports this file alone."""
    pin(repo, "base", "v1.0.0")
    path = repo.schema_dir / "samples.yaml"
    edit(path, "sio:001050\n", "sio:001050\n    slots:\n    - sample\n")
    assert run(freeze_imports, "release", "v0.2.0", "--out", tmp_path / "out") == 0
    assert run(verify_release, "offline", "v0.2.0", "--dir", tmp_path / "out") == 1
    output = capsys.readouterr()
    assert "samples: LinkML cannot load this file alone. ValueError" in output.err
    assert 'unknown slot: "sample"' in output.err
    assert "profile: same model as with local files" in output.out


@pytest.fixture
def online(run):
    return lambda: run(
        verify_release, "online", "v0.2.0", "--timeout", 1, "--pause", 0.1
    )


def test_online_check_uses_the_release_by_address(repo, publish, online, capsys):
    pin(repo, "base", "v1.0.0")
    publish("v0.2.0")
    assert online() == 0
    assert "16 combinations" in capsys.readouterr().out


def test_online_check_notices_what_is_wrong(repo, web, publish, online, capsys):
    pin(repo, "base", "v1.0.0")
    assert online() == 1
    assert "404" in capsys.readouterr().err, "nothing is published yet"

    out = publish("v0.2.0")
    released = edit(out / "samples.yaml", "classes:", "# an older copy\nclasses:")
    assert online() == 1
    assert "delivers a different content" in capsys.readouterr().err
    write(out / "samples.yaml", released)

    # The upstream profile itself imports a local file, which works only in its own repository.
    base = web[1] / "base/v1.0.0/schema/base.yaml"
    original = edit(base, "- linkml:types", "- linkml:types\n  - part")
    assert online() == 1
    assert "nobody else can resolve" in capsys.readouterr().err

    # The upstream profile leads to a second version of itself.
    second = f"- linkml:types\n  - {web[0]}/base/v1.1.0/schema/base"
    write(base, original.replace("- linkml:types", second))
    assert online() == 1
    assert "The prefix 'base' has to be the same everywhere" in capsys.readouterr().err
    edit(web[1] / "base/v1.1.0/schema/base.yaml", "/base/v1.1.0/", "/base/v1.0.0/")
    assert online() == 1
    assert "two versions of the same schema" in capsys.readouterr().err


def test_online_check_names_a_missing_redirect(repo, tmp_path, publish, online, capsys):
    """GitHub Pages delivers the files, but the address of one of them leads nowhere."""
    config = tmp_path / "repo/versioning.toml"
    edit(config, "/profile/samples/{version}", "/no-rule/{version}")
    pin(repo, "base", "v1.0.0")
    publish("v0.2.0")
    assert online() == 1
    assert "redirect of its address is missing" in capsys.readouterr().err


def test_gen_yaml_notices_another_version(repo, web, publish, tmp_path):
    """The documentation relies on this: a profile that imports two versions is stopped by gen-yaml and gen-project."""
    pin(repo, "base", "v1.0.0")
    released = yaml.safe_load(read(publish("v0.2.0") / "profile.yaml"))
    profile = {
        "id": "https://example.org/another",
        "name": "another",
        "prefixes": released["prefixes"],
        "default_prefix": "ex",
        "imports": ["linkml:types", "profile:schema/profile", "base:schema/base"],
    }
    path = tmp_path / "another.yaml"
    write(path, yaml.safe_dump(profile))
    YAMLGenerator(str(path)).serialize()
    edit(path, "/base/v1.0.0/", "/base/v1.1.0/")
    with pytest.raises(ValueError, match="mismatch"):
        YAMLGenerator(str(path)).serialize()


# ----------------------------------------------------------------------------------------------------------------------
# Moving `latest`
# ----------------------------------------------------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("new", "current", "expected"),
    [
        ("v0.1.0rc1", None, True),
        ("v0.1.0rc2", "v0.1.0rc1", True),
        ("v0.1.0rc10", "v0.1.0rc9", True),
        ("v0.1.0rc1", "v0.1.0rc2", False),
        ("v0.1.0", "v0.1.0rc2", True),
        ("v0.2.0rc1", "v0.1.0", False),
        ("v1.10.4", "v2.0.1", False),
        ("v1.10.0", "v1.9.0", True),
        ("v1.0.0", "v1.0.0", True),
    ],
)
def test_becomes_latest(new, current, expected):
    entries = [("dev",)] + ([(current, "latest")] if current else [])
    assert becomes_latest(new, json.loads(versions(*entries))) is expected


# ----------------------------------------------------------------------------------------------------------------------
# Compatibility of the published versions
# ----------------------------------------------------------------------------------------------------------------------


def test_compatibility_of_published_versions(repo, web, publish):
    folder = web[1]
    for name in ("profile", "samples"):  # published before imports were pinned
        text = read(repo.schema_dir / f"{name}.yaml")
        write(folder / f"profile/v0.1.0/schema/{name}.yaml", text)
    pin(repo, "base", "v1.0.0")
    publish("v0.2.0")
    pin(repo, "base", "v1.1.0")
    publish("v0.3.0")
    entries = ("dev",), ("v0.3.0", "latest"), ("v0.2.0",), ("v0.1.0",)
    write(folder / "profile/versions.json", versions(*entries))

    results = check_compatibility.check_all(repo)
    assert [(r.version, r.status, r.upstream) for r in results] == [
        ("v0.3.0", "fixed", {"base": "v1.1.0"}),
        ("v0.2.0", "fixed", {"base": "v1.0.0"}),
        ("v0.1.0", "not fixed", {"base": "latest"}),
    ]
    (folder / "base/v1.1.0/schema/base.yaml").unlink()
    statuses = [r.status for r in check_compatibility.check_all(repo)]
    assert statuses == ["broken", "fixed", "not fixed"]


def test_server_error_is_not_a_missing_file(repo, monkeypatch):
    def fetch(url):
        raise urllib.error.HTTPError(url, 503, "Service Unavailable", {}, None)

    monkeypatch.setattr(check_compatibility, "fetch", fetch)
    with pytest.raises(urllib.error.HTTPError):
        check_compatibility.check(repo, "v0.2.0", is_latest=True)
