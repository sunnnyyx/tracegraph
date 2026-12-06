# Security and public-demo deployment

## Identities and rotation

TraceGraph assumes a trusted operator controls the identity registry, filesystem, and host. Each identity is bound to one workspace. An administrator can upload, delete, and inspect metrics. An analyst can search and read sources from their assigned workspace. Saved investigations belong to their original actor.

For a deployed registry, use `token_sha256` with a lowercase, 64-character SHA-256 digest in place of the local `token` field. Generate high-entropy tokens with `python -m app credentials` and use `python -m app token-hash` to hash a token without placing it in shell history. TraceGraph stores only digests in memory and compares them in constant time. The plaintext registry form is supported for private local setup.

Replace an actor’s digest and restart the API to rotate it. Remove the actor and restart the API to revoke it. To let a replacement user keep access to existing traces, retain the workspace and actor name. This is a small operator-managed registry with up to 30 identities. It provides no SSO, self-service provisioning, or automatic expiry.

## Document handling and isolation

- SQLite uses one file per workspace. The server derives the database from the authenticated identity and applies workspace and actor checks before reading indexed passages or saved investigations.
- Uploads have extension and MIME checks, a 2 MiB size cap, a PDF magic-byte check, and UTF-8 text validation. PDF parsing runs in a separate process with a 15-second limit. On Linux it also has a 256 MiB address-space limit. The parser bounds pages, decoded content streams, and extracted text. Compose limits the entire worker to 512 MiB.
- Body size is bounded and browser requests are same-origin. No permissive CORS middleware is configured. The browser UI and API have separate restrictive content security policies. HTTPS requests receive HSTS, and the proxy template adds HSTS and nosniff.
- The browser inserts document contents as text. Uploads can contain false or misleading claims, and citations identify their source. TraceGraph uses neither model tool calls nor arbitrary file execution.
- A single-process limiter bounds search and investigation requests per actor and failed authentication per client address. Limits reset each minute and are lost on restart. This is a local application safeguard. For a public host, size and configure a perimeter limit separately, and trust only the actual proxy addresses when resolving client IPs.
- Application logs are JSON with route templates, latency, status, and request IDs. Admin-only `/metrics` exposes process-local HTTP counters and durations. The public proxy template keeps metrics on the local host.
- Backups contain document contents and query data. Keep them outside the public build, restrict file access, and test restores. `.env`, `.state/`, and backup files are ignored by Git. On a real repository, run `gitleaks git --redact` before publication. The CI workflow scans history after a full checkout.

## Read-only public demo

Create a separate volume containing only the fictional seed corpus. Configure a demo analyst token for that workspace and set `TRACEGRAPH_READ_ONLY=1`. Visitors can search and try a supported structured question. Structured results are returned without writing a saved query, and uploads, deletion, retries, feedback, and starting evaluations are rejected. The CLI seed command is an operator action available even in a read-only deployment. Do not populate the demo volume with private material.

The single-host template lives in [deploy/Caddyfile](../deploy/Caddyfile). Set `TRACEGRAPH_DOMAIN` to a host you control, point DNS to that machine, and run the template with Caddy after Compose is healthy on loopback. If the host uses a different port, configure the upstream accordingly. Keep the service on loopback, manage bearer digests out of band, and verify TLS and client IP handling on the deployment host before sharing a URL.

Compose runs non-root containers with a read-only base filesystem, writable named storage, a temporary filesystem for the worker, dropped capabilities, a memory limit for the worker, and separate health checks. It pins the Python base image by digest. The release workflow scans the built image with Trivy and fails on fixable high or critical findings. The Dockerfile applies targeted Debian security updates for OpenSSL and zstd. Rebuild without a stale package layer when reviewing new fixes. Scale-out, host compromise, centralized identity, and advanced denial-of-service protection are outside the current design.
