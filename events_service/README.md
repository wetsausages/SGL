# Events backend

Run from the repository root:

```powershell
python -m pip install -r events_service/requirements.txt
python -m events_service
```

Events is disabled by default. Configure `events_service/config.json`,
`events_service/.env` (`EVENTS_PROXY_TOKEN`, `EVENTS_DISCORD_API_KEY`,
`EVENTS_INTERNAL_TOKEN`) before enabling.
See [configuration, API and recovery](docs/events-backend-operation.md).

The bot runs separately. It owns Discord interactions and delivery; this service
owns event data, policy, scheduling and the web API. Never run two backend writers
against the same database, or point the backend at the bot's SQLite file.

No live Events data has been migrated by this change. If the earlier in-process
version was enabled outside this workspace, stop both processes and back up its
SQLite database before migrating its `events_*` tables (including audit, requests,
resources and delivery rows) into the new Events database. Do not start against an
empty database and assume existing Discord resources will be adopted automatically.

## Staff console and isolated UI preview

The backend now serves the staff console at `/` with Discord login. For a local
review without Discord or production data, run `python -m events_service.preview`
and open http://127.0.0.1:8090. See the [webapp guide](webapp/README.md) for the
control inventory and preview isolation rules.


## Central SSO (2026-11-26)

Production login now belongs to `identity_service`. Events requires
`EVENTS_PROXY_TOKEN` and accepts only the trusted identity proxy, while its role
checks use the generic bot API with `EVENTS_DISCORD_API_KEY`. Old direct Discord OAuth
variables are no longer used. See [staging setup](../identity_service/README.md).
Keep `delivery_enabled: false` while refining the authenticated webapp. The local
preview is unchanged and still runs without Discord or production authentication.
