# Staff webapp

The console is served by `EventsWeb` at `/`. It uses the existing same-origin
OAuth/session/CSRF API; no frontend build or Node dependencies are needed.

## Local review without Discord

From the repository root:

```powershell
python -m events_service.preview
```

Open http://127.0.0.1:8090. Override the port with `--port 8091` if needed.

This explicit preview command creates a temporary SQLite database, sample events,
a template, and a sample uncertain delivery. You act as a preview Event Lead.
Mutations and scheduling use the real domain service. No Discord worker runs;
notifications remain queued. Restarting the preview discards all changes.

The preview binds only to loopback, checks Host/Origin, and uses a random CSRF token.
It is a separate entry point, not a production authentication bypass or config flag.
Do not expose it through a public proxy. In production, continue using
`python -m events_service`, with normal Discord login and staff-guild role checks.

## Control surface

- Events: search, lifecycle filters, readiness, visibility and delivery counts.
- Creation/configuration: details, image and voice destination, local-zone scheduling,
  one-off/weekly recurrence, explicit DST fold, dynamic lists and minima, audience
  selection rules, native Interested mapping, cutoff, warning and reminder offsets.
- Scoped edits: this occurrence or this-and-future; list identity retained on rename.
- Event overview: publish, start, extend, end early, cancel occurrence and end series.
  Actions show confirmation and backend conflicts are displayed without discarding
  an editor draft. Schedule edits direct users to cancel/recreate.
- Own signups: join, withdraw, recurring commitment, occurrence skip and explicit
  single-list switching. No controls for editing another participant's signup.
- Templates: create, inspect, edit, delete, use for creation, or save event settings.
- History: all closed occurrences, archived rosters and full actor/source snapshots.
- Delivery: pending/failure state and Lead-only retry with uncertain-operation review.

The session API supplies current roles to show Lead-only controls. Backend role
checks remain authoritative on every request. Snowflake channel IDs remain strings
through the browser so JavaScript number precision cannot alter them.

## Review priorities and limits

This is a functional first layout, not final visual design. Discord user and channel
IDs are shown until a directory/name lookup API exists. The history inspector exposes
JSON snapshots for full detail; a readable change-by-change diff can follow. Images
use HTTPS URLs rather than upload storage. Scope and lifecycle validation remains
in the backend instead of being duplicated in browser code.

The application is plain HTML/CSS/ES-module JavaScript. Syntax and HTTP integration
checks cover asset serving, preview mutations, revision conflicts and cross-origin
protection. Browser visual/interaction QA is still required; no browser automation
was available during this implementation pass.


## Team and admin areas

The team console stays at `/`; operational queues and technical audit snapshots are
at `/admin/`. Configure `roles.staff.admin` in `identity_service/config.json` using
the staff-server role ID. Admin is independent of `event_lead`/`event_staff`, and both
page access and APIs enforce it.
The preview user has all roles for reviewing both areas. The team sees only a simple
update status and readable signup history; admin can inspect and retry delivery.
