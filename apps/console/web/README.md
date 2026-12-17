# AIGP Console web

Lightweight React UI for the Control, Build, and Execute planes.

```bash
npm install
npm run dev
```

The browser calls only the Console API. It contains no AWS SDK or cloud
credentials. Build visibly ends at CI; deployment and operations remain in
Execute.

API reads, commands and generated-artifact downloads share one admission slot
per Console page, held through response consumption and artifact verification.
At most 32 requests wait, with 30-second waiting and active-request limits.
Cancellation, sign-out and principal changes discard queued work; credentials
and identity are checked again immediately before dispatch. The transport never
automatically retries commands. An aborted or timed-out command can have an
unconfirmed server result, so its durable idempotency key remains available for
an explicit retry. This queue limits one page's bursts; other tabs and clients
still share the server's capacity.

OIDC callback processing consumes each authorization code once and disables
sign-in while pending. Return paths retain ordinary bookmarks but reject
callback routes, credentials and external destinations. The header version
identifies the Console runtime configuration; SDK releases remain available
through the same release link.
