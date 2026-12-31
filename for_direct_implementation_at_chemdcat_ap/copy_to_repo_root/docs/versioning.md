# Versioning of ChemDCAT-AP

## Versioning scheme: SchemaVer

ChemDCAT-AP follows the **SchemaVer** scheme ([introduced by Snowplow](https://snowplow.io/blog/introducing-schemaver-for-semantic-versioning-of-schemas), also used by [Human Cell Atlas](https://github.com/HumanCellAtlas/metadata-schema/blob/master/docs/evolution.md#schema-versioning) and [OpenLineage](https://github.com/OpenLineage/OpenLineage/blob/main/spec/Versioning.md)). SchemaVer is designed for data schemas, where the critical question is *"will existing data still validate?"*, unlike SemVer, which is designed for code APIs.

Given a version number **MODEL.REVISION.ADDITION**:

| Increment | When | Effect on existing data |
|---|---|---|
| **MODEL** | A breaking schema change that prevents interaction with *any* historical data (e.g. removing a mandatory slot, changing a `class_uri`) | All existing data must be migrated |
| **REVISION** | A schema change that may prevent interaction with *some* historical data (e.g. making an optional slot mandatory, narrowing a range) | Some existing data may need updates |
| **ADDITION** | A schema change compatible with *all* historical data (e.g. adding a new optional slot, adding a new class) | No data migration needed |

### Examples of each level

- **ADDITION** (0.1.0 → 0.1.1): Adding an optional `comment` slot to `DataGeneratingActivity`
- **REVISION** (0.1.x → 0.2.0): Making `rdf_type` on `DataGeneratingActivity` mandatory (previously recommended)
- **MODEL** (0.x.y → 1.0.0): Restructuring the `QuantitativeAttribute` to use a different ontology alignment

Versions are tagged in git (e.g. `v1.2.3`) and published as [GitHub releases](https://github.com/nfdi-de/chem-dcat-ap/releases) with changelogs.

## Relationship to DCAT-AP+ versions

ChemDCAT-AP imports DCAT-AP+, which in turn tracks [DCAT-AP](https://github.com/SEMICeu/DCAT-AP/releases). Changes in either upstream schema propagate to ChemDCAT-AP, but not automatically.

ChemDCAT-AP imports **a specific DCAT-AP+ version** rather than the latest release. This ensures that a tested, production-stable combination of schemas is used. The version is part of the prefix `dp` in the schema files. When a new DCAT-AP+ release is available, a pull request that changes this version is opened automatically. The ChemDCAT-AP maintainers evaluate its impact and merge it once the full test suite passes.

The version impact on ChemDCAT-AP depends on the nature of the change, whether upstream or internal:

| Change | Version impact |
|---|---|
| DCAT-AP+ adds new optional slots or classes | ADDITION (new capabilities available, no breaking changes) |
| DCAT-AP+ changes cardinality, ranges, or `slot_uri` values | REVISION or MODEL, depending on whether ChemDCAT-AP's own classes or slots are affected |
| Major DCAT-AP+ version change | Likely MODEL bump |
| ChemDCAT-AP adds new classes, slots, or mixins | ADDITION |
| ChemDCAT-AP narrows a range, adds a required constraint, or changes a `class_uri`/`slot_uri` | REVISION (if backward-compatible) or MODEL (if breaking) |
| ChemDCAT-AP removes or renames a class or slot | MODEL |

## Versions in prefixes

Each published schema file has a prefix of its own, and each of these prefixes contains the version:

```yaml
prefixes:
  dp: https://w3id.org/nfdi-de/dcat-ap-plus/v1.1.0/
  dp-chem: https://w3id.org/nfdi-de/dcat-ap-plus/chemistry/v1.2.3/
  dp-chem-entity: https://w3id.org/nfdi-de/dcat-ap-plus/chemistry/entity/v1.2.3/
  dp-chem-react: https://w3id.org/nfdi-de/dcat-ap-plus/chemistry/reaction/v1.2.3/
  dp-mat: https://w3id.org/nfdi-de/dcat-ap-plus/materials/v1.2.3/
```

The definition of a class, or the cardinality of its slots, can change from one version to the next. Because of the version, such a prefix always stands for the same definitions, both in an import and in the address of a class.

- **Addresses that change:** classes and slots without a term from another vocabulary have a new address in each version, for example `https://w3id.org/nfdi-de/dcat-ap-plus/chemistry/entity/v1.2.3/PolymerMixin`. The same applies to the SHACL shapes.
- **Addresses that stay:** most classes and slots use terms from other vocabularies, for example `CHEBI:33250` for `Atom`. These do not depend on the version.

The overview of [all published versions](../../compatibility.html) shows which DCAT-AP+ version they contain. Versions marked as *not fixed* were published before this was introduced. They import the latest DCAT-AP+ version, or files that have to be copied.

## Importing ChemDCAT-AP in another schema

1. Copy the complete `prefixes:` section of the schema file that you import, for example from `https://w3id.org/nfdi-de/dcat-ap-plus/chemistry/v1.2.3/schema/chem_dcat_ap.yaml`, and add your own prefix.
2. Import by these prefixes. You do not need a copy of any file:

```yaml
imports:
  - linkml:types
  - dp-chem:schema/chem_dcat_ap
```

If you need only a part of ChemDCAT-AP, import one of its other files instead. Each of them contains all that are listed below it:

| Import | Adds |
|---|---|
| `dp-chem:schema/chem_dcat_ap` | datasets and activities in chemistry |
| `dp-chem-react:schema/chemical_reaction_ap` | chemical reactions |
| `dp-chem-entity:schema/chemical_entities_ap` | chemical entities, such as substances and atoms |
| `dp-mat:schema/material_entities_ap` | materials and samples |
| `dp:schema/dcat_ap_plus` | DCAT-AP+ |

What to pay attention to:

- **Change all versions together.** ChemDCAT-AP contains the DCAT-AP+ version that it was tested with. To switch to another version, copy its prefixes again. Different versions do not fit together, and LinkML refuses them with a message such as `Prefix: dp mismatch between ...`.
- **Run `gen-yaml` or `gen-project` first.** They report such a mismatch. `gen-shacl` and `gen-pydantic` do not, and silently use the version that your own file declares.
- **Copy all prefixes, not only the five above.** LinkML does not reliably take them over from imported files. If one is missing, the result contains `dcat:Dataset` instead of the complete address, and `gen-shacl` may not finish ([linkml#3933](https://github.com/linkml/linkml/issues/3933)).
- **Do not use `latest` in a prefix.** The file behind it has a version in its own prefix, so the two do not fit together.

## Publishing a version

For maintainers: a version is published by pushing its tag. The workflow `deploy-docs` then

1. tests the schema files as they are in the repository, where they import each other as local files,
2. writes the version into all prefixes, generates the documentation and all other formats from that, and checks that LinkML sees the same model in the published files as in the local ones,
3. puts the version online, but hides it in the version menu,
4. uses the version by its addresses, as another schema would do it,
5. shows it in the version menu, and lets `latest` point to it if it is the newest one.

If step 4 fails, the version stays hidden, `latest` does not change, and an issue explains what to do. Create the GitHub release, which also publishes the Python package, only after the workflow has finished.

To see the result before, run for example `just prepare-website v1.2.3`. It writes to `docs/` and `tmp/`, to files that Git ignores.

In the repository itself, only `dp` contains a version. The prefixes of ChemDCAT-AP get theirs when a version is published. To import another DCAT-AP+ version without waiting for the automatic pull request, run for example `just pin dcat-ap-plus v1.2.3`. This also adds prefixes that are missing.

## Dynamic versioning in development

During development, the version string in the schema YAML header is managed by [`setuptools-scm` / `hatch-vcs`](https://github.com/pypa/hatch-vcs) via a dynamic versioning plugin. This is why the schema header shows a version like:

```yaml
version: "0.1.0rc3.post21.dev0+913fb36"
```

This string is **auto-generated from git tags**. Hence, it should not be edited manually. The components mean:

| Part | Meaning |
|---|---|
| `0.1.0rc3` | The last git tag (release candidate 3 of version 0.1.0) |
| `.post21` | 21 commits since that tag |
| `.dev0` | Development build |
| `+913fb36` | The git commit hash |

On tagged releases, the version simplifies to the clean SchemaVer string (e.g. `0.1.0`).
