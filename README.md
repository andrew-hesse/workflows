# workflows

Reusable GitHub Actions workflows shared across the `andrew-hesse` repos.

The workflows are public so callers can audit pinned commits with their
own read tokens. They resolve credentials from the caller's secrets.

Companion repos, deliberately kept separate because each has a different
consumption mechanism:

| Repo | Holds | Consumed as |
| --- | --- | --- |
| `andrew-hesse/workflows` (this one) | reusable workflows | `uses: andrew-hesse/workflows/.github/workflows/<file>@dec8af8b738681575754771b2ed8bd0d1c40c627 # v4.3` |
| `andrew-hesse/biome-config` | shared Biome config | `github:andrew-hesse/biome-config#<tag>` in `package.json` |
| `andrew-hesse/renovate` | shared preset for private repositories | `github>andrew-hesse/renovate` in `renovate.json` |

Renovate cannot read the private preset from this public repository.
Keep the standalone Actions policy in `renovate.json`, as in `biome-config`.
Review the action commits and `actions.lock` together before merging.

They cannot be merged into one repo. npm and pnpm cannot install a
**subdirectory** of a git repo, so the Biome package has to sit at a repo root.
Reusable workflows must sit directly in `.github/workflows/`; GitHub does not
support subdirectories there.

## Workflows

### `workflow-lint.yml`

Audits the calling repo's own workflows with [zizmor], which catches Actions
security problems that `actionlint` does not: credential persistence, template
injection, over-broad permissions, unpinned actions.

```yaml
jobs:
  workflow-lint:
    permissions:
      contents: read
    uses: andrew-hesse/workflows/.github/workflows/workflow-lint.yml@dec8af8b738681575754771b2ed8bd0d1c40c627 # v4.3
```

Pin the **commit**, with the tag as a trailing comment. A bare `@v1` fails
zizmor's own `unpinned-uses` audit, so the linter rejects the line that calls it.
Resolve the commit an annotated tag points at with
`git ls-remote <url> 'refs/tags/v1^{}'`; the tag object's own hash is not it.

Inputs: `persona` (`regular`, `pedantic`, `auditor`), `min-severity`, `runs-on`.

The standards action runs at the workflow's own revision. It checks policy
and actionlint syntax, scans changed commits with Gitleaks in redacted mode,
and verifies the caller's Actions lock online. It checks workflows and local
composites for package-store caches, preserving build-output caches. Its
positive and negative tests run before it checks the repository.

Commit `.github/workflows/actions.lock`. Keep full commit pins and release
comments on external actions and reusable workflows. After changing a workflow,
run `gh actions-lock --no-narrow --no-interactive`, review the direct and transitive
changes, then run `gh actions-lock --verify`. The offline `--verify-local` check
only confirms coverage. The lock covers action steps. Each reusable workflow
provider locks its own steps.

The [policy and migration guide](STANDARDS.md) lists applicable checks and
time-limited exceptions. Run the checks on Linux x64.

Zizmor runs in annotation mode, not SARIF. The action defaults to uploading SARIF to
the security tab, which requires GitHub Advanced Security and therefore fails on
a private repo.

### Reproducing the gate locally

The action runs zizmor's **online** audits by default, so an offline local run is
weaker than CI and will pass code that CI rejects. On one repo this was the
difference between 0 findings and 18. Always include the token:

```sh
GH_TOKEN=$(gh auth token) uvx zizmor --min-severity low .
```

The online-only audit that matters most is `ref-version-mismatch`: a SHA whose
trailing comment names a tag the SHA does not actually point at (for example
`actions/checkout@9c091bb…` commented `# v7` when that commit is `v7.0.0`). Fix
the comment; never bump the SHA to match the comment.

### `docker-build.yml`

Validate a PR on a GitHub-hosted runner with just `contents: read`.
Use the same `context`, `platforms`, `target` and `timeout-minutes` as publication.
It can read build layers but has no registry login, push or cache export.

### `docker-publish.yml`

buildx build, pushed to `ghcr.io`, authenticated by the caller's own
`GITHUB_TOKEN`. No stored registry credential.

```yaml
jobs:
  build:
    permissions:
      contents: read
      packages: write
    uses: andrew-hesse/workflows/.github/workflows/docker-publish.yml@dec8af8b738681575754771b2ed8bd0d1c40c627 # v4.3
    with:
      image-name: andrew-hesse/my-app
      title: my-app
      description: What the image is
```

**The caller must grant `packages: write`.** A reusable workflow can only narrow
the caller's token, never widen it, so declaring it here is not enough.

Publication runs only on a default-branch push or a manual dispatch on that
branch. In v4, replace PR calls using `push: false` with `docker-build.yml` and
remove the PR job’s package write permission.

Set `target` to build a named stage of a multi-stage Dockerfile; empty (the
default) builds the last stage. Each target gets its own GitHub Actions cache
scope, so two images built from one Dockerfile do not overwrite each other's
layer cache.

Inputs: `image-name`, `title`, `description` (all required), `platforms`
(default `linux/amd64`), `context` (default `.`), `target` and `timeout-minutes`.

The caller keeps its own `on:` triggers, `paths:` filter and `concurrency` group.
Those are per-repo decisions: the `paths:` filter depends on the repo's layout,
and the `concurrency` group is what stops two merges racing to publish `:latest`.

### `node-ci.yml`

Both Node jobs default to Node 26 LTS. Use `node-version-file: .node-version`
to share a pin with local development. A library can add a separate run on
its oldest supported Node major using `node-version`.

The standard pnpm PR gate: install, then lint, typecheck, test and build.

```yaml
jobs:
  ci:
    permissions:
      contents: read
    uses: andrew-hesse/workflows/.github/workflows/node-ci.yml@dec8af8b738681575754771b2ed8bd0d1c40c627 # v4.3
    with:
      node-version-file: .node-version
```

This needs no input per script only because the script vocabulary is
standardised (see `CI.md` in `ahesse/docs`): `lint`, `typecheck`, `test` and
`build` mean the same thing in every repo.

Inputs: `node-version`, `node-version-file`, `test-script` (default `test`),
`run-build`, `timeout-minutes`, `require-worker-observability` (default `true`),
`npm-token-op-ref`, `runs-on`.

Before lint, a `Worker observability` step fails the job unless every
`wrangler.json`, `wrangler.jsonc` or `wrangler.toml` at the repository root
keeps Workers Logs on, at the top level and in each `env.*` block
(`ahesse/docs` `cloudflare/observability.md`). A repo with no Wrangler config
passes. The step prints each environment it read and the total, and it fails
if it read none.

It reads the config through the repo's own Wrangler, `unstable_readConfig` and
`experimental_readRawConfig`, so JSONC, TOML and environment inheritance resolve
exactly as at deploy time. Those exports carry no stability promise. When a
Wrangler upgrade renames one, the step fails, naming the Wrangler version,
instead of passing without checking. Fix the step here rather than turning it
off in the caller. Set `require-worker-observability: false` only for a Worker
the owner has exempted, with the reason in a comment beside it.

It does not cache the pnpm store, and neither does `e2e.yml`. setup-node keys
that cache on the lockfile hash with no fallback, and a pull request's cache
entries are visible only to that pull request, so most restores miss and each
miss uploads the whole store (about 200 MB) after the job. Every job installs
from the registry instead, which is what a miss does anyway. The measurements
are in `ahesse/docs` `github/self-hosted-runner.md`.

Point `test-script` at a stricter script where the repo has one. A repo whose
gate was a coverage run with enforced floors would otherwise have to re-run its
whole suite in a second job to keep that floor, since a gate may get stronger
but never weaker.

A repo needing setup the vocabulary cannot express (a system binary, a service
container) keeps its own `ci.yml`. It does **not** pass a shell command in as an
input: injecting `run:` content through an input is the template-injection shape
the linter flags.

### `e2e.yml`

The Playwright suite: install, install browsers, run one script, upload the
report.

```yaml
jobs:
  e2e:
    permissions:
      contents: read
    uses: andrew-hesse/workflows/.github/workflows/e2e.yml@dec8af8b738681575754771b2ed8bd0d1c40c627 # v4.3
    with:
      node-version-file: .node-version
```

The caller's `playwright.config.ts` owns how the suite runs. In particular its
`webServer.command` is where an app that needs building, migrating or serving
before the tests does that work, so a repo whose e2e needs `wrangler dev` and a
D1 migration pass needs no extra inputs here.

Inputs: `node-version`, `node-version-file`, `browsers` (default `chromium`,
empty string for all), `test-script` (default `test:e2e`), `timeout-minutes`,
`artifact-name`, `retention-days`, `npm-token-op-ref`, `runs-on`.

It runs on `ubuntu-latest`, **not** in the `mcr.microsoft.com/playwright`
container. What the container buys is a preinstalled browser set, and that
install takes under a minute on a GitHub-hosted VM. What it costs: the image
bakes its own Node, so a repo on a different `engines.node` layers `setup-node`
on top regardless; its tag duplicates the `@playwright/test` version and can
drift from it, and a mismatch makes Playwright re-download browsers at run time;
and its overlayfs file locking is slow enough that wrangler's local D1 loses a
startup race and fails with `SQLITE_BUSY` unless that state sits on tmpfs.

Browsers are not cached: the key has to track the resolved Playwright version
exactly, a stale entry gives a confusing mismatch rather than a clean miss, and
`--with-deps` installs the OS packages either way.

### Running on the box runner

`node-ci.yml`, `workflow-lint.yml` and `e2e.yml` take `runs-on`, a JSON list
of runner labels (default `["ubuntu-latest"]`). A private repo whose GitHub
App installation registers runners on box passes:

```yaml
    with:
      runs-on: '["box"]'
```

Each job there gets a fresh container with 8 cores and 6 GiB, no Docker daemon
and no route to the home LAN (`ahesse/docs` `github/self-hosted-runner.md`).
`docker-publish.yml` has no such input: it builds with Docker, so it stays on
GitHub's runners. Never pass it from a public repo: anyone's pull request would
run on box.

### `smoke.yml`

Run this after a successful production deployment. Give the job
`permissions: {}`, set `needs` to the job that promoted the release, and supply
three string inputs. Use a stable public HTTPS route, with no credentials,
query string or fragment. The job checks the response up to six times and
never logs bodies or redirect targets.

```yaml
  smoke:
    needs: deploy
    permissions: {}
    uses: andrew-hesse/workflows/.github/workflows/smoke.yml@dec8af8b738681575754771b2ed8bd0d1c40c627 # v4.3
    with:
      url: https://example.com/health
      check: json
      expected: "ok"
```

| `check` | What must match `expected` |
| --- | --- |
| `title` | Text in the HTML title on HTTP 200, ignoring case |
| `json` | The top-level `status` of a JSON object on HTTP 200 |
| `access` | The Cloudflare Access team hostname on HTTP 302 and the login path for the requested host |
| `denied` | Exact plain text on HTTP 403 for a client that should be rejected |

The job runs without checkout, secrets or redirect following. A protected
route confirms the access policy at the edge. Keep any authenticated health
checks and checks for a specific deployed version.

If you copy this workflow and its `$/` action into a private repository,
grant `contents: read` to the calling job and the called job. GitHub needs
that permission to download the private action archive. Callers of this
public workflow can keep `permissions: {}`.

## Inspect pipeline health

With Python 3.10+ and GitHub CLI authenticated to the intended account,
run the report from this checkout. Supply each repository explicitly.

```sh
python3 -I -B scripts/pipeline_health.py andrew-hesse/workflows --limit 10 \
  --workflow-pin andrew-hesse/workflows@dec8af8b738681575754771b2ed8bd0d1c40c627
```

The command prints JSON and makes only GET requests. It reads the latest
PR workflow runs, the jobs from their latest attempts, open Renovate PRs,
configuration issues and default-branch workflow files. It also reports the
most recent deploy, publish, release, Docker, build or container workflow
seen in the last 50 pushes with workflow runs. Treat an empty result as
missing evidence. It does not include deployments managed outside Actions.

- `--limit` sets the number of PR workflow runs per repo, from 1 to 100.
  Multiple workflows on one PR count separately. Reruns are signals to
  investigate. They do not establish that a test is flaky.
- Times are seconds. Wall time runs from workflow creation to completion
  of the last job that ran. It includes waiting and excludes reruns,
  skipped jobs and runs without a recorded job finish.
  Job start wait measures creation to start and can include dependency
  waits. Runtime measures start to finish. Percentiles use nearest rank.
- `renovate_config_issues` lists open configuration errors reported by the bot.
  Check these even when there are no dependency PRs. After fixing the config,
  confirm the bot clears the issue on its next run.
- `renovate_dashboard` is null if the bot has no open Dependency Dashboard.
  Check `problems` for a Repository Problems section and `rerun_requested` for
  a checked manual run box. The timestamp is the last issue edit. Anyone
  editing the checklist can change it, so verify job activity separately.
- `--stale-days` defaults to seven days since the last Renovate PR update.
  Check results include commit statuses. A missing, skipped-only or
  truncated set of checks cannot produce a passing result.
- `--workflow-pin` optionally compares literal provider references at the
  default branch commit. Lock presence is separate from online verification.
  Investigate other refs before deciding whether to update them.

Collection errors produce a nonzero exit code and a per-repository error.
The report never merges PRs or retries runs. Keep its output private.

## Conventions these encode

- Every action is pinned to a **commit SHA** with the version in a trailing
  comment. Tags are mutable, so `@v4` is a supply-chain hole.
- `persist-credentials: false` on every checkout. By default the job token is
  written to `.git/config`, where any later step can read it; none of these jobs
  push.
- `permissions: {}` at workflow level, with each job granting only what it needs.
- An explicit `timeout-minutes`, so a hung job does not run to GitHub's 6 hour
  default.

## Versioning

Callers pin a **commit**, with the tag name as a trailing comment. That is
immutable, and it is what zizmor's `unpinned-uses` audit requires.

The trade-off is deliberate: a fix here does **not** reach callers by itself, and
the `v1` tag must **not** be moved onto a later commit. Moving it would make every
caller's `# v1` comment name a tag its pinned commit no longer belongs to, which
is exactly what zizmor's `ref-version-mismatch` audit fails on.

So releases work like any other dependency:

1. Change a workflow here, merge it.
2. Tag the new commit. **Bump the major only for a change a caller must react
   to**: a removed or renamed input, a new required input, a narrower default.
   Anything additive gets a point release (`v3.1`).
3. Repoint the usage examples, in this README and in each workflow's header
   comment, at the new tag. They are what a new caller copies, so an example
   naming an older release wires that caller to it. Resolve the commit with
   `git ls-remote <url> 'refs/tags/vX.Y^{}'`; the annotated tag's own hash is not
   it.
4. Renovate raises the pin bump in each consuming repo, since it manages the
   `github-actions` datasource and updates SHA pins with their comments.

Callers therefore stay on a known-good commit until a bump is reviewed, rather
than silently inheriting whatever `v1` points at today.

Step 2 is not cosmetic. Renovate reads `workflow-lint.yml@<sha> # v3.1` as
version `v3.1` at that digest, so the tag decides which lane the bump takes: a
point release is grouped with the non-major updates and auto-merges on the
fortnightly schedule, while a major sits behind manual review and a 14 day
release-age gate. Numbering a purely additive release as a new major puts a
no-op change through the slowest path, and callers drift in the meantime.

[zizmor]: https://docs.zizmor.sh/
