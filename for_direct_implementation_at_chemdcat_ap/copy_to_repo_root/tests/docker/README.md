# Test of the whole release chain

Plays through releases of DCAT-AP+ and of this profile, on your computer and without publishing anything. The real
workflow files are executed, in a simulated GitHub. You need Docker, and about six minutes.

```sh
docker compose -f tests/docker/compose.yaml run --build --rm chain
docker compose -f tests/docker/compose.yaml down
```

The first command takes this repository as it is on your computer, including changes that are not committed yet, and
DCAT-AP+ from GitHub. It stops with an explanation at the first thing that is not as it should be. For example, DCAT-AP+
has to put its version into the prefix `dp`. If its main branch on GitHub does not do this yet, set `UPSTREAM_REPO`.

Downloaded packages, repositories and logs are kept in the volume `release-chain_work` for the next run. To delete it,
use `docker compose -f tests/docker/compose.yaml down --volumes`.

| Variable | Use it to |
|---|---|
| `UPSTREAM_REPO` | take DCAT-AP+ from a folder on your computer. Write the complete path. |
| `W3ID_ORG` | test changed redirects, in a folder with a clone of [perma-id/w3id.org](https://github.com/perma-id/w3id.org) |

| Option of the first command | Use it to |
|---|---|
| `--files FOLDER` | test files before they are in a repository. It starts from both repositories on GitHub, and copies the files of this folder over this one. |
| `--upstream-files FOLDER` | do the same for DCAT-AP+. The folder has to be in `UPSTREAM_REPO`. |

## What happens

1. This profile publishes a version with the DCAT-AP+ version that it is pinned to.
2. DCAT-AP+ publishes a version, and `latest` moves to it.
3. The daily check notices it and opens a pull request that pins the new version. In the schema files, only the prefix `dp`
   changes.
4. The pull request is merged. Then DCAT-AP+ publishes a version with a renamed class, which this profile uses. The version
   from step 1 does not change.
5. The daily check opens a pull request that says that the tests fail. Meanwhile this profile publishes a second version. It
   is tested from local files, put online but hidden, used by its w3id.org addresses, and only then becomes `latest`.
   In between, one redirect is missing: the version stays hidden and an issue is opened, until the jobs are run again.
6. Another profile imports the second version and gets the DCAT-AP+ version that it was tested with. If it declares another
   one as `dp`, LinkML refuses it.
7. The weekly check notices when an imported version disappears, and when it is back.
8. A maintenance release of an older version does not become `latest`.

After a release, it also looks at a page of the website and into the Python package. Both must have the addresses of this
version.

## What is real, and what is simulated

| | |
|---|---|
| Workflows | The files in `.github/workflows` of both repositories: `deploy-docs`, `handle-upstream-release`, `check-schema-compatibility`, and `pypi-publish` if there is one. It builds the Python package, but does not upload it. The others are not part of the chain and do not run. |
| Published schemas | Downloaded from the `gh-pages` branches of both repositories |
| w3id.org | An Apache with the current configuration and rules of [perma-id/w3id.org](https://github.com/perma-id/w3id.org) |
| GitHub Actions | `actions.py` runs the steps of a workflow, `expressions.py` evaluates its conditions, `gh.py` replaces the GitHub CLI |
| GitHub Pages | `pages.py` shows the `gh-pages` branches, some seconds after a push |

## When it stops

The last lines say what is wrong, usually with the end of a log. If a website could not be reached, start it again: the
workflows download from the internet, as they do on GitHub.

All logs of all workflow runs can be copied from the container `pages`, as long as it exists:

```sh
docker compose -f tests/docker/compose.yaml cp pages:/work/logs release-chain-logs
```

## What it cannot show

The simulation follows the documentation of GitHub, including permissions, outputs, skipped jobs and concurrency. It
cannot show whether the settings of the real repository are right, for example whether workflows may open pull requests.
