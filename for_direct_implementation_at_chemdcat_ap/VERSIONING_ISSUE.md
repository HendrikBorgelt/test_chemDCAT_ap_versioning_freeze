# Put versions into our prefixes, and import fixed versions of DCAT-AP+ and of our own schema files

## Problem

Our published schema files contain imports like these:

```yaml
imports:
  - dp:latest/schema/dcat_ap_plus
  - chemical_entities_ap
```

- **`latest` changes.** Each release of DCAT-AP+ changes all versions of ChemDCAT-AP that are already published. An old
  version can stop working without anybody having touched it.
- **`chemical_entities_ap` is a local file.** Whoever imports a published version has to copy all four files and keep them
  up to date. This concerns all profiles that build on ours, such as CoreMeta4Cat.

We have w3id.org addresses for all files, but we cannot simply write them into the imports: the address of a new version
works only after the version is published, and we have to test it before.

## Proposal

- In a published version, each schema file has its own prefix, and each prefix contains the version. The files import each
  other by these prefixes. So a name always leads to the same definition, no matter whether it is used in an import or as
  the address of a class:

  ```yaml
  prefixes:
    dp: https://w3id.org/nfdi-de/dcat-ap-plus/v0.1.0rc5/
    dp-chem-entity: https://w3id.org/nfdi-de/dcat-ap-plus/chemistry/entity/v0.1.0rc5/
  imports:
    - dp:schema/dcat_ap_plus
    - dp-chem-entity:schema/chemical_entities_ap
  ```

- On `main`, only `dp` has a version, and we import our own files as local files. We can work on them as before.
- The release workflow writes the other versions, and tests the result twice:
  1. Before publishing, LinkML looks up the new addresses in a local folder.
  2. The version is published without being announced: it is hidden in the version menu, and `latest` does not move. Now
     the addresses work, and the version is tested as others will use it. Only after that it becomes `latest`.
- A daily workflow opens a pull request when there is a new version of DCAT-AP+, with the result of our tests.
- A weekly workflow checks that everything our published versions import still exists.

DCAT-AP+ has to publish its versions in the same way, with the version in the prefix `dp`. The imports work with the
redirects at w3id.org as they are. New rules there would let the address of a single class lead to its page.

What this means for others:

- Classes and slots without a term from another vocabulary get a new address with each release. Most have such a term.
- Who imports our schema declares all of its prefixes. LinkML does not take them over reliably
  ([linkml#3933](https://github.com/linkml/linkml/issues/3933)).

## To do

- [ ] dcat-ap-plus: add the files from
      [this folder](https://github.com/HendrikBorgelt/test_dcat_ap_plus_versioning_freeze/tree/main/for_direct_implementation_at_dcat_ap_plus),
      before its next release
- [ ] chem-dcat-ap: add the files from
      [this folder](https://github.com/HendrikBorgelt/test_chemDCAT_ap_versioning_freeze/tree/main/for_direct_implementation_at_chemdcat_ap),
      its README describes the steps
- [ ] Allow workflows to open pull requests, in *Settings > Actions > General*
- [ ] Decide whether the versions published so far should be repaired
- [ ] Do the same in CoreMeta4Cat, with ChemDCAT-AP as the imported profile
