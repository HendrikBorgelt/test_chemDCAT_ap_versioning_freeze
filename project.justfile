## Add your own just recipes here. This is imported by the main justfile.

# Overriding recipes from the root justfile by adding a recipe with the same
# name in this file is not possible until a known issue in just is fixed,
# https://github.com/casey/just/issues/2540

# Run Python tests and report test coverage
[group('special dcat-ap-plus model')]
coverage:
  uv run python -m coverage run -m pytest
  uv run python -m coverage html

# Show what the schema files import, and in which version
[group('versioning')]
imports:
  uv run python scripts/freeze_imports.py show

# Import another release of an upstream profile, e.g. "just pin dcat-ap-plus v0.1.0rc6"
[group('versioning')]
pin upstream version: && _gen-artifacts gen-python
  uv run python scripts/freeze_imports.py pin {{upstream}} {{version}}

# Build the website of a release, with versions in the prefixes of the schema files, and check these files
[group('versioning')]
prepare-website version:
  rm -rf tmp/release tmp/project
  uv run python scripts/freeze_imports.py release {{version}} --out tmp/release --local-imports
  @# gen-yaml comes first because it reports prefixes that do not fit together. gen-shacl, for example, does not.
  just source_schema_dir=tmp/release dest=tmp/project _gen-yaml _gen-artifacts gen-doc
  uv run python scripts/freeze_imports.py release {{version}} --out {{distrib_schema_path}}
  uv run python scripts/verify_release.py offline {{version}} --dir {{distrib_schema_path}}

# Put the same prefixes into src/, to build the Python package of a release
[group('versioning')]
prepare-package version: && gen-python
  uv run python scripts/freeze_imports.py release {{version}} --out {{source_schema_dir}} --local-imports

# Regenerate the artifacts under project/ that are published with the documentation
_gen-artifacts:
  uv run gen-project {{config_yaml}} -d {{dest}} {{source_schema_path}}
  rm -f {{dest}}/*.py
