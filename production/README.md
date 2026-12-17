# Production switch

The repository runs with a demo or a production hardening profile.
[`hardening.toml`](hardening.toml) holds the active `mode` and every difference
between the two profiles as data. To switch:

```bash
production/switch.sh production   # or: production/switch.sh demo
```

The script sets the mode, checks the profile and writes
`production/generated/console.env` (not committed) for a local Console. Then:

1. Commit `production/hardening.toml`.
2. Re-run the tests and the local gate.
3. Redeploy hosted Console stacks with `apps/console/infra/tools/host.py`. It
   passes the profile's infra values as CloudFormation parameters.
4. Restart any local Console with the generated env file.

`AIGP_FULL_TESTS=1` skips nothing for one test or gate run, without switching.
[docs/production-hardening.md](../docs/production-hardening.md) lists what each
profile changes, the risk of each item, what stays on in both, and how to add a
toggle.

Target (plan X-2 and section 5.8): the profiles differ only in the nine
approved demo relaxations; X-2 adds their values to this file. See
[platform planes](../docs/platform-planes.html) and
[the plan](../docs/ROADMAP.md).

## Restoring deleted code

Demo work also deleted 48 unused compatibility facades and 6 unreferenced
Console definitions. Switching profiles does not bring them back. To restore
them:

```bash
production/restore.sh --with-compat-facades
```

The script applies `patches/compat-facades.patch` with
`git apply --3way --index`. It does not commit. A real conflict stops with
conflict markers to resolve by hand. Afterwards, review `git diff --cached`
and run the production gate:

```bash
python3 tools/local_ci.py --output /absolute/path/to/new/validation-evidence
```

The patch is the exact reverse of one commit. Regenerate it only if that
commit is rewritten.
