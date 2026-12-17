# Security

Keep vulnerability details and suspected credentials out of public issues, pull
requests, logs and screenshots. Report a vulnerability through GitHub private
vulnerability reporting: open the repository's **Security** tab and choose
**Report a vulnerability**
([form](https://github.com/farzamf-git/aigp/security/advisories/new)).
Never include a working secret; identify its type and affected location instead.

## Supported versions

Security fixes target the current `main` branch and the latest SDK patch release.
Older releases retain their immutable artifacts and provenance; upgrading is
preferred to modifying a published archive. A release's source, dependencies,
signed inputs and live deployment can have different versions. Verify the actual
deployment before assuming that it contains a source fix.

## Credentials and deployment data

Use short-lived credentials and secret references. Do not commit tokens, private
keys, `.env` files, exported credentials, customer data or unredacted telemetry.
Public certificates, account identifiers, artifact digests and signing-key
references can be provenance rather than secrets. Their inclusion is not a grant
of access. Review environment-specific references before redistributing a demo.

If a credential is exposed, revoke or rotate it first, then assess affected
systems and repository history. Removing a file from the latest commit does not
remove it from older commits, tags, forks, releases or caches. Coordinate any
history rewrite with maintainers and downstream consumers.

## Local release checks

Install Gitleaks 8.30.1 or newer from its official distribution, then run:

```bash
python3 scripts/check_secrets.py
```

The check scans current tracked files, non-ignored untracked files and history
reachable through all local refs. It retains the upstream detectors, disables
inline scanner bypasses and reports locations without printing matched values.
The reviewed exceptions require both a precise path and a complete benign line;
they do not exclude entire documents or test directories.

Before a public release, fetch the refs that will be published and repeat this
check on the final source. Also review release archives, attachments, dependency
licenses and deployment examples. A scanner result is evidence within its scope,
not a guarantee that all confidential information has been identified.

GitHub Actions are not required or enabled by this check. Run it locally or in an
approved external build service as part of the release review.
