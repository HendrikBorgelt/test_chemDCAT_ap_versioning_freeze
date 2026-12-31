# Fixed versions for ChemDCAT-AP

Files for [chem-dcat-ap](https://github.com/nfdi-de/chem-dcat-ap), ready to copy. They replace the first attempt in
[pull request 123](https://github.com/nfdi-de/chem-dcat-ap/pull/123) and solve two problems:

1. **Published versions change afterwards.** They import `latest` of DCAT-AP+, so every release of DCAT-AP+ changes all
   published versions of ChemDCAT-AP, too.
2. **Published schema files do not work on their own.** They import each other as local files, so whoever uses them has
   to copy all of them. Their w3id.org addresses could not be used, because they only work after the release, while
   the files have to be tested before it.

## What changes

In a published version, each schema file has its own prefix with the version in it, and the files import each other by
these prefixes. The release workflow writes them, nobody has to do it by hand:

```yaml
version: "0.1.0rc5"
prefixes:
  dp: https://w3id.org/nfdi-de/dcat-ap-plus/v0.1.0rc5/
  dp-chem: https://w3id.org/nfdi-de/dcat-ap-plus/chemistry/v0.1.0rc5/
  dp-chem-entity: https://w3id.org/nfdi-de/dcat-ap-plus/chemistry/entity/v0.1.0rc5/
  dp-chem-react: https://w3id.org/nfdi-de/dcat-ap-plus/chemistry/reaction/v0.1.0rc5/
  dp-mat: https://w3id.org/nfdi-de/dcat-ap-plus/materials/v0.1.0rc5/
imports:
  - linkml:types
  - dp:schema/dcat_ap_plus
  - dp-chem-entity:schema/chemical_entities_ap
  - dp-chem-react:schema/chemical_reaction_ap
```

On `main`, only `dp` has a version. The own schema files are still imported as local files, so that they can be changed
and tested together:

```yaml
prefixes:
  dp-chem: https://w3id.org/nfdi-de/dcat-ap-plus/chemistry/
  dp: https://w3id.org/nfdi-de/dcat-ap-plus/v0.1.0rc5/
imports:
  - linkml:types
  - dp:schema/dcat_ap_plus
  - chemical_entities_ap
  - chemical_reaction_ap
```

A prefix always stands for one version of one file. So the definition behind a name cannot change any more, and LinkML
stops if somebody mixes two versions. Classes and slots without a term from another vocabulary, and all SHACL shapes,
get a new address with each release.

## How to use these files

Do this in both repositories before DCAT-AP+ publishes its next version:

1. **dcat-ap-plus:** copy its files, they are in
   [its own test repository](https://github.com/HendrikBorgelt/test_dcat_ap_plus_versioning_freeze/tree/main/for_direct_implementation_at_dcat_ap_plus).
   Without them, its next version has a prefix `dp` without a version, and does not fit to this one. The current
   version v0.1.0rc5 does fit, because it does not have this prefix yet.
2. **chem-dcat-ap:** copy the content of [`copy_to_repo_root`](copy_to_repo_root) into the root folder. This replaces
   `deploy-docs.yaml` and `pypi-publish.yaml` in `.github/workflows`, `docs/versioning.md` and `project.justfile`. All
   other files are new. The four are based on `main` at commit 19968c07. If one of them has changed since then, merge both
   versions.
3. Pin the current version of DCAT-AP+:

   ```sh
   just pin dcat-ap-plus v0.1.0rc5
   ```

   This changes `dp` and its import in three schema files, and regenerates the artifacts. It also declares prefixes that
   are missing, in all four files. For example, `chemical_entities_ap.yaml` uses `CHEMINF` and `CHMO`, but only
   `chem_dcat_ap.yaml` declares them.

   Keep `dcatap_plus` for now, because v0.1.0rc5 uses this prefix for its own names. Delete it as soon as a later version
   is pinned.
4. In *Settings > Actions > General*, activate *Allow GitHub Actions to create and approve pull requests*.
5. After merging, start the workflow *Check schema compatibility* once by hand. If you like, add its badge to the README:

   ```markdown
   [![schema imports](https://img.shields.io/endpoint?url=https://nfdi-de.github.io/chem-dcat-ap/badge.json)](https://nfdi-de.github.io/chem-dcat-ap/compatibility.html)
   ```

The imports work with the redirects at w3id.org as they are. The address of a single class, such as
`https://w3id.org/nfdi-de/dcat-ap-plus/chemistry/entity/v0.1.0rc5/PolymerMixin`, needs new rules there. Without them it leads
to a page that does not exist, or to a start page.

These files are copies of the ones that this test repository uses itself. Only two are different: `versioning.toml` has
other addresses, and `pypi-publish.yaml` does not exist here. If you change something here, copy the files again with
`python tests/test_drop_in.py`.

To see all of this at work before you change anything, let Docker play through the releases of both repositories with
these files. [The README of the test](copy_to_repo_root/tests/docker/README.md) explains it. You need clones of both test
repositories. Set `UPSTREAM_REPO` to the complete path of the one of dcat-ap-plus, and run this in the root folder of the
other one:

```sh
docker compose -f tests/docker/compose.yaml run --build --rm chain --files for_direct_implementation_at_chemdcat_ap/copy_to_repo_root --upstream-files for_direct_implementation_at_dcat_ap_plus/copy_to_repo_root
```

The two test repositories have also done it on GitHub, on 31 December 2026:

1. DCAT-AP+ published
   [v0.5.1](https://hendrikborgelt.github.io/test_dcat_ap_plus_versioning_freeze/v0.5.1/schema/dcat_ap_plus.yaml).
2. The daily check opened a
   [pull request](https://github.com/HendrikBorgelt/test_chemDCAT_ap_versioning_freeze/pull/16) that pins it.
3. ChemDCAT-AP published
   [v0.4.6](https://hendrikborgelt.github.io/test_chemDCAT_ap_versioning_freeze/v0.4.6/schema/chem_dcat_ap.yaml). The
   [three jobs](https://github.com/HendrikBorgelt/test_chemDCAT_ap_versioning_freeze/actions/runs/52957975111) took three
   minutes. The [table of all versions](https://hendrikborgelt.github.io/test_chemDCAT_ap_versioning_freeze/compatibility.html)
   shows what each one imports.

The class pages of these two versions show raw Markdown, because the test repositories still had an old `mkdocs.yml`. The
real repositories do not have this problem. Not tried on GitHub: a release that fails, and w3id.org, because the test
repositories use the addresses of their own websites.

## The workflows

| Workflow | Runs | What it does |
|---|---|---|
| `handle-upstream-release` | daily | Looks for a new version of DCAT-AP+. Opens a pull request that pins it, and says whether the tests pass with it. |
| `deploy-docs` | on a version tag | Publishes a version in three steps, see below. For `main` and pull requests, nothing changes. |
| `pypi-publish` | on a version tag, and on a release | As before. Only the version is written into the prefixes first, so that the Python package has the same addresses as the website. |
| `check-schema-compatibility` | weekly | Checks whether everything that the published versions import still exists. Publishes `compatibility.html` and `badge.json`, and opens an issue if `latest` is affected. |

The three jobs of a release:

1. `build-docs` tests the schema files with local imports. Then it writes the version into the prefixes, and generates the
   website from that. `gen-yaml` runs first, because it reports prefixes that do not fit together. Then the job compares the
   published files with the local ones: LinkML finds the new addresses in a local folder through an import map, so nothing
   has to be online yet. The version is put online under its number, but it is hidden in the version menu, and `latest`
   does not move.
2. `verify-release` waits until all addresses deliver exactly these files. Then it uses each of them in a new profile
   that has no other file, with eight LinkML generators.
3. `promote-release` shows the version in the menu, and moves `latest` if this is the newest version.

If the second job fails, the third one does not run, and an issue explains what to do.

## How do I …

**… publish a version?** Push the tag, as before. Create the GitHub release, which publishes the Python package, after the
workflow has finished.

**… repeat a failed check,** for example after a missing redirect was added at w3id.org? Choose *Re-run failed jobs* in the
workflow run. To withdraw the version instead: `uv run mike delete --push v0.1.0rc5`.

**… switch to another version of DCAT-AP+?** Merge the pull request of the daily check, or run `just pin`.

**… fix v1.10 while v2.0 is out?** Create a branch from the tag `v1.10.3`, commit the fix, and push the tag `v1.10.4`. The
pinned version belongs to the branch, and `latest` stays at v2.0.

**… add a schema file?** Add it to `versioning.toml` with a new prefix, and its redirect to w3id.org, before the next
release. The tests fail if a file is missing in `versioning.toml`, or if a file uses a prefix that nobody declares.

**… repair the versions that are already published?** This is optional. It changes their imports to complete addresses,
with the DCAT-AP+ version that was the latest one when they were published. Their prefixes stay as they are, because they
are part of addresses that others may have used. For example in a working copy of the branch `gh-pages`:

```sh
uv run python scripts/freeze_imports.py repair v0.1.0rc4 dcat-ap-plus=v0.1.0rc5 --dir ../gh-pages/v0.1.0rc4/schema
```

| ChemDCAT-AP | v0.1.0rc1 | v0.1.0rc2 | v0.1.0rc3 | v0.1.0rc4 |
|---|---|---|---|---|
| DCAT-AP+ | v0.1.0rc3 | v0.1.0rc3 | v0.1.0rc4 | v0.1.0rc5 |

**… do the same in another profile, such as CoreMeta4Cat?** See the next section.

## CoreMeta4Cat

It works in the same way, as soon as ChemDCAT-AP has published a version in the new form. Until then, CoreMeta4Cat can stay
as it is. The next version of DCAT-AP+ does not break it, although it imports `latest`. Only a few names, such as
`dp:SupportiveEntity`, are not replaced by complete addresses, because CoreMeta4Cat does not declare `dp`.

1. Copy the same files, except for the folder `tests/docker`, and merge the workflows with the existing ones.
2. In `versioning.toml`, write the prefixes and addresses of its own files. ChemDCAT-AP becomes the profile it builds on.
   Its four files are listed as they are here, for example:

   ```toml
   [upstream.chem-dcat-ap]
   pages = "https://nfdi-de.github.io/chem-dcat-ap"

   [upstream.chem-dcat-ap.files.chem_dcat_ap]
   prefix = "dp-chem"
   address = "https://w3id.org/nfdi-de/dcat-ap-plus/chemistry/{version}/schema/chem_dcat_ap"
   ```

3. Delete its copies of the four files, and run `just pin chem-dcat-ap v0.1.0rc5`. This sets all five prefixes together,
   including `dp`. So CoreMeta4Cat gets the version of DCAT-AP+ that ChemDCAT-AP was tested with.

Steps 2 and 3 were tried with its main branch of December 2026. The model stays the same: 208 classes and 697 slots. Three
things have to be solved there:

- **Redirects:** w3id.org does not know any addresses of CoreMeta4Cat yet. Each of its files needs one for all versions,
  like those of ChemDCAT-AP, before it can publish a version in this form.
- **Excel tools:** they read the copied files directly. In `load_merged_schema` in `scripts/generate_schema_docs.py`, read
  only `EDITABLE_MODULE_FILES` from the folder, and add the others from their addresses. Then all of its tests pass:

  ```python
  from freeze_imports import Config, fetch, pinned_versions

  config = Config()
  version = pinned_versions(config)["chem-dcat-ap"]
  for file in config.upstream["chem-dcat-ap"].files.values():
      modules.append(yaml.safe_load(fetch(f"{file.url(version)}.yaml")))
  ```

- **Slots in the wrong file:** `coremeta4cat_simulation_ap.yaml` uses 29 slots that only `coremeta4cat.yaml` defines, from
  `adsorbate` to `zero_point_energy_correction`. So nobody can import this file alone, and the check before a release stops.
  Move them to `coremeta4cat_simulation_ap.yaml`.

## Why …

**… does each file have to declare so many prefixes?** LinkML does not reliably take them over from an imported file. If one
is missing, the result contains `dcat:Dataset` instead of the complete address, without any warning, and `gen-shacl` may
not finish. The reason is [linkml#3933](https://github.com/linkml/linkml/issues/3933). `just pin` and the release workflow
add what is missing, and a test says if a schema file uses a prefix that nobody declares.

**… is `latest` not used for imports any more?** The file behind `latest` has a version in its own prefix. If another file
declares the same prefix with `latest`, they do not fit together, and LinkML refuses to load them. `latest` still works
for the website and for downloads.

**… is there no version in the prefixes on `main`?** It would have to be changed before each release, and between two
releases it would be wrong. The workflow knows it from the tag.

**… does chem-dcat-ap look for new versions, instead of being told by dcat-ap-plus?** Telling another repository needs a
token with access to it, which somebody has to create and renew. Looking needs nothing.

**… is there no pull request, although DCAT-AP+ has a new version?** Either there was one for this version that somebody
has closed, or GitHub has switched off the schedule. It does this in public repositories after 60 days without any
activity. The page of the workflow in *Actions* then has a button to enable it again.

**… do the checks of these pull requests not start by themselves?** GitHub asks for approval if a workflow has opened the
pull request: *Approve workflows to run*. The result of the tests is already in the description.
