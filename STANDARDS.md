# Adopting the v4 workflow gate

Run this gate on pull requests. Give the calling job `contents: read`.
The workflow checks out the full commit range without storing the token.
It runs its own policy code at the pinned workflow revision. It never
installs a caller's project dependencies or runs a caller-provided script.

## Checks

- Start workflows with `permissions: {}`, grant scopes to each job, set
  runner timeouts and turn off checkout credential persistence. Pin actions
  and external workflow calls to full commits. Pin the 1Password CLI inside
  the pinned installer action too.
- Set `package-manager-cache: false` in setup-node. Keep package stores out
  of actions/cache and pnpm/action-setup. Build-output caches are fine.
- Commit and [verify the Actions lock](README.md#workflow-lintyml). The
  verifier receives only the read token. Repositories that only call reusable
  workflows get an empty list per workflow and no `dependencies` mapping.
  Use zizmor 1.33.1 or later and leave the generated file intact. Review every changed dependency
  and never accept a moved tag without confirming its provenance.
- Gitleaks scans PR base to head, or before to after on push, with merge
  diffs, redaction and the built-in rules. Dispatches inspect the last
  commit. Keep staged scans in local hooks.
- Ignore both `.worktrees/` and `.claude/worktrees/`. If using Lefthook,
  set `assert_lefthook_installed: true`. Use vault and item IDs in committed
  environment references. Extend the owner's Renovate preset or use a
  standalone policy with the seven-day hold and pinned action digests.
- pnpm projects use Node 26 in `.node-version`, exact pnpm 12 in
  `packageManager`, a committed lockfile and `minimumReleaseAge: 10080`.
  Keep strict age enforcement. An exceptional release needs an exact
  version and a preceding comment of the form
  `# published YYYY-MM-DD: reason`. Remove it at seven days.
- Apps expose `lint`, `typecheck`, `test`, `fix` and `verify`. Run Biome
  with `--error-on-warnings` and the v2 base or an equivalent standalone
  configuration. Tool-only manifests without scripts skip the app checks.

## Temporary migrations

Only `node`, `biome`, `scripts`, `hooks` and `worktrees` permit temporary
exceptions. If needed, add a key to `.github/standards-exceptions.json`
with a named owner, a reason, and ISO dates for creation and expiry.

```json
{
  "node": {
    "owner": "platform",
    "reason": "Vendor support for Node 26 is due in the next release",
    "created": "2026-12-10",
    "expires": "2026-12-24"
  }
}
```

Expiry is exclusive at UTC midnight. A window over 30 days, a future
creation date, an expired rule or an unused exception fails the check.
Remove the entry in the PR that fixes the violation.

## Reproducing a run

From a clone of this repository on Linux x64 with Python 3.10–3.14,
venv, curl, tar and Git available, run the following commands.

```sh
action="$PWD/.github/actions/standards"
tools=$(mktemp -d)
bash "$action/install.sh" "$tools"
"$tools/venv/bin/python" -I -B "$action/test_standards.py"
"$tools/venv/bin/python" -I "$action/standards.py" --owner andrew-hesse --actionlint "$tools/actionlint"
"$tools/gh-actions-lock" --verify --no-interactive
```

To check another repo, change to its root before the last two commands and
supply its GitHub owner. actionlint 1.7.12 reads temporary copies with
GitHub's same-revision `$/` references translated to `./`. The adapter
recognizes Ubuntu 26.04 and removes only the supported `queue: max` key
from concurrency mappings. Actual workflow files stay unchanged. The gate
uses actionlint's built-in rules consistently across hosted and self-hosted
runners. The [online zizmor check](README.md#reproducing-the-gate-locally)
also verifies version comments.
