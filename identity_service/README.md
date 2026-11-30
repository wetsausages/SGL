# Central identity service and staging integration

Implemented 2026-11-26; live staging verification is still required. No credentials,
live guild resources or production configuration were changed during implementation.

## Processes and ownership

| Process | Default listener | Owns |
| --- | --- | --- |
| TLS reverse proxy (your deployment) | HTTPS 443 | TLS termination, preserve the configured Host; forward all platform traffic to SSO. |
| `python -m identity_service` | 127.0.0.1:8084 | Discord OAuth, durable platform sessions, CSRF checks, authenticated app forwarding. |
| `python -m events_service` | 127.0.0.1:8081; internal 8082 | Events webapp/API, event policy and scheduling. |
| `python -m bot.main` (from `SGLBot/`) | 127.0.0.1:8083 | Discord bot + integration RPC (`/rpc/membership`, `/rpc/voice_channels`, `/rpc/health`). |

Run `identity_service` and `events_service` from `SGL/`, and `bot.main` from `SGLBot/`. This initial layout mounts Events at `/`,
SSO at `/auth/`, and identity inspection at `/_identity/session`. Add future apps
under unique slash-terminated paths in `identity_service/config.json`; the longest matching
path wins and is stripped before forwarding. Apps must generate links/assets for
their public mount. Keep all participating same-origin apps trusted: path routing
is not browser-origin isolation. Subdomains require a deliberate handoff redesign.

The generic bot integration API (`bot/integration/module.py`) is separate from Events
delivery (`delivery_enabled: false` in `events_service/config.json`).

## Configuration order

1. In `SGLBot/config/discord_integration.json`, set `guilds.main` and `guilds.staff` to the
   two guild IDs and enable the integration after configuring its service credentials.
2. In `SGLBot/.env`, set `DISCORD_TOKEN`, `MAIN_COMMAND_SYNC_GUILD_ID`,
   `STAFF_COMMAND_SYNC_GUILD_ID`, `IDENTITY_DISCORD_API_KEY`, and `EVENTS_DISCORD_API_KEY`.
3. Invite the Discord application to both guilds (`Guild Install`).
4. In `identity_service/config.json`, set `origin` (`https://staff.sglifers.com`),
   per-guild `roles` (`main` and `staff` mapping scope names like `admin`, `event_lead`,
   `event_staff` to explicit Discord role IDs), and `enabled: true`.
   Register `https://YOUR-HOST/auth/callback` as the Discord OAuth redirect.
5. In `events_service/config.json`, set `main_guild`, `staff_guild`, `origin`, and
   `enabled: true` (keep `delivery_enabled: false` until ready).
6. Supply environment variables via `identity_service/.env` and `events_service/.env`
   (auto-loaded on startup) or the process supervisor.
7. Configure HTTPS forwarding as in `identity_service/deploy/nginx.example.conf`. Do not expose
   application/internal listeners directly or proxy 8082/8083 publicly.
8. Start the three processes and visit the HTTPS platform origin. A roleless Discord
   user may authenticate successfully but must be denied Events access.

## Secrets and environment

Generate separate random secrets of at least 32 characters for each connection.
Do not reuse the bot token or OAuth client secret as an internal credential.

| Variable | Processes that need it |
| --- | --- |
| `DISCORD_TOKEN` | SGLBot only; the single Discord bot token, loaded from its untracked `.env` or process environment. |
| `SSO_DISCORD_CLIENT_ID`, `SSO_DISCORD_CLIENT_SECRET` | Identity only. |
| `EVENTS_PROXY_TOKEN` | Identity and Events; verifies trusted proxy assertions. |
| `EVENTS_DISCORD_API_KEY` | Events and bot; grants only configured main/staff directory lookups. |
| `EVENTS_INTERNAL_TOKEN` | Events; its existing internal delivery API credential. Also needed by the bot when Events delivery is explicitly enabled later. |

Optional path overrides: `SSO_CONFIG`, `EVENTS_CONFIG`,
`DISCORD_INTEGRATION_CONFIG`, `EVENTS_DATABASE`. Optional Events-to-bot address:
`EVENTS_BOT_URL` (defaults to http://127.0.0.1:8083).
Identity storage defaults to `identity_service/data/identity.sqlite3`.
All default listeners are loopback. Off-host communication must use TLS and private
network access controls. Each future service gets a distinct internal API credential,
allowed guild aliases, and identity-to-upstream token.

## Language-independent application contract

The proxy strips browser cookies, Authorization and user-supplied identity headers.
It forwards these trusted headers only after verifying the central session:

- `X-SGL-Proxy-Token`: unique configured credential for the selected application.
- `X-SGL-User`: stable Discord user ID; no implicit Staff/Admin classification.
- `X-SGL-CSRF`: the central session's CSRF token.
- `X-SGL-Origin`: configured public platform origin.

An app verifies the proxy credential, refuses direct requests, and applies its own
permissions using the Discord facts API. Never turn a successful login into an
implicit grant of staff privileges. Return a 403 for missing permissions, not a
login loop. Events now enforces this contract on all production routes and no longer
registers its own Discord callback or local-session logout. Old `events_session`
cookies and any retained legacy session rows cannot authenticate.

`GET /_identity/session` returns `{user, csrf, expires}` for the current session.
Writes require `Origin` matching the platform origin and `X-CSRF-Token` matching the
session token. `POST /auth/logout` revokes the central session. App-side sessions must
not bypass the proxy's validation. Protected API requests without a session return
401 JSON; page requests redirect to `/auth/login?return_to=...`.

Cookies are opaque, host-only, Secure, HttpOnly and SameSite=Lax. Session tokens are
hashed at rest. Default lifetime is seven days absolute and one day idle, configurable
up to thirty days. OAuth state is browser-bound, single-use and expires after ten
minutes. A new completed login replaces the browser's prior session; logout and
expiry apply across every app on its next request. Already-running requests cannot
be recalled. No Discord access token is retained in the session database.

## Generic Discord API

Requests: authenticated `POST /rpc/{operation}` with JSON and
`Authorization: Bearer SERVICE_TOKEN`. The response is `{result: ...}`.

- `health`, `{}`: connection state and presence in the client's authorized guilds.
- `membership`, `{guild: "main" | "staff", user: "DISCORD_ID"}`: user ID, guild ID,
  `member`/`absent`/`unknown`, role IDs and verification time. Unknown never means left.
- `voice_channels`, `{guild: "main"}`: visible voice-channel IDs, names, categories
  and ordering. Other configured aliases are permitted only within client scope.

No Event Lead/Staff semantics exist in this API. Events maps guild-scoped role IDs
in `events_service/directory.py`. A configured guild mismatch or unknown membership
fails authorization closed. The webapp's `/api/directory/voice-channels` endpoint now
uses this API; replacing its raw-ID field with a picker is the next UI refinement.

## Verification and operations

Automated tests cover OAuth browser binding/replay, redirect validation, identity
header spoofing, shared sessions across two apps, CSRF, idle/absolute expiration,
persistent storage, session replacement, logout, Events role loss behind SSO,
per-service guild scopes, and unknown-vs-absent membership. They use fake Discord
responses; they are not proof of a successful live Discord login or invitation.

Before enabling staging, verify actual HTTPS cookie behavior, OAuth callbacks,
app switching, logout, role revocation, channel lookup and service outages. Stop
SSO: protected apps must not become reachable through a fallback proxy route.
Stop the bot: identity login can still succeed, but Events role checks must deny
unverifiable access. Stop Events: the proxy returns a controlled unavailable error.

Back up the identity SQLite database safely with SQLite backup facilities or while
stopped, including WAL considerations. Protect it as authentication state. Restoring
old session data can restore previously revoked sessions; invalidate sessions after
an auth-database restore. Never log callback query strings, cookies, credentials or
proxy identity headers. The identity runner disables access logs for this reason.

This proxy supports ordinary bounded HTTP requests/responses (1 MiB request and
8 MiB response), not WebSockets or streaming uploads. Applications needing those
capabilities require an explicit transport extension. There is no OIDC provider,
password database, MFA implementation or dependency on a proprietary identity vendor.
The isolated Events preview remains local-only and does not pass through this SSO.


## Confirmed staging destinations

- Platform origin: `https://staff.sglifers.com`.
- Discord OAuth redirect: `https://staff.sglifers.com/auth/callback`.
- Main test guild: `1045020358354423951`.
- Staff test guild: `1574588630750470146`.

These values are now recorded in the tracked configuration. Both services and event
posting remain disabled. Still needed: role IDs, OAuth client ID/secret, the three
internal credentials, DNS/TLS configuration, bot invitations, and live verification.
The shared guild IDs override legacy Events-local guild fields at config load.
