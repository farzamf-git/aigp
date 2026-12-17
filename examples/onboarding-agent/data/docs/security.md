# Security

Keep vulnerability details and suspected credentials out of public issues, pull
requests, logs and screenshots. The responsible GitHub maintainer is
the owner of [farzamf-git/aigp](https://github.com/farzamf-git/aigp). Use the repository's
[private vulnerability-reporting form](https://github.com/farzamf-git/aigp/security/advisories/new) for confidential disclosure
when that form is available. Never include a working secret; identify its type
and affected location instead.

At the 26 October 2026 review, this repository was private and its reporting
settings endpoint returned 404 to an authenticated administrator. GitHub
[documents this reporting feature for public repositories](https://docs.github.com/en/code-security/security-advisories/working-with-repository-security-advisories/configuring-private-vulnerability-reporting-for-a-repository).
The selected channel is GitHub private vulnerability reporting. At public
launch, the responsible maintainer must enable it and verify that the linked
form works. Reporting is not advertised as enabled at this review checkpoint.

If the form is unavailable, request reporting availability from the identified
maintainer using only a non-sensitive channel request; keep technical details
unsent until a confidential channel is available. A GitHub profile identifies
maintainer ownership and is not a private-message endpoint.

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
