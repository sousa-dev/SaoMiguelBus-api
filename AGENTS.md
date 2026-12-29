# AGENTS.md

## Overview

São Miguel Bus API — branch **`revamp`**.

| Area | Path | Status |
|------|------|--------|
| **Legacy API** | `legacy/src/` | Django 3.0 — frozen, ETL + compat reference |
| **New backend** | `src/` (promoted from `boilerplate/`) | Django 5 via **djast** — Azores Hub per [SDD](https://github.com/sousa-dev/SaoMiguelBus/tree/revamp/SDD) |
| **Planning** | `SaoMiguelBus/SDD/` (sibling repo) | Source of truth for architecture |

---

## Mobile app update check (`tenancy` — shipped)

Remote nudge / force-update for native builds. Compares the client semver to per-platform release settings stored in **`AppReleaseConfig`** (one row per island, editable in Django admin under **App release configs**).

- `GET /api/v3/app/update-check?platform=ios|android&version=<semver>` — tenant-scoped (`X-Island`). Returns `updateRequired`, `currentVersion`, `clientVersion`; when behind also `updateMode` (`optional` \| `required`) and `storeUrl`.
- **Live values:** edit `ios_current_version`, `android_current_version`, update modes, and store URLs in admin — takes effect immediately (no redeploy).
- **Env bootstrap:** `APP_RELEASE_*`, `APP_UPDATE_*_MODE`, `APP_STORE_*_URL` seed new rows via `get_or_create` and the `0014_appreleaseconfig` migration (see `src/src/.env.example`). Changing env after a row exists does not override admin values.

## In-app store review (`tenancy` — shipped)

Remote kill switch for native store rating prompts, stored on **`AppReleaseConfig`** alongside update/store settings.

- `GET /api/v3/bootstrap` includes `inAppReviewEnabled` (bool, default `false`) and `storeUrls: { ios, android }` from the island's release config row.
- **Live toggle:** Django admin → **App release configs** → **In-app review** → `in_app_review_enabled`. Takes effect on next bootstrap fetch (client cache ~5 min).
- Migration: `0015_appreleaseconfig_in_app_review_enabled.py`. New rows default to disabled.

## Error monitoring (AIssue — shipped)

Errors go to [AIssue](https://aissue.dev), domain **São Miguel Bus API** (https://aissue.dev/app/domains/16). Settings: `AISSUE_*` in `src/src/settings.py` (see `src/src/.env.example`).

- **Off** unless `AISSUE_DSN` is set, and while `DEBUG=True` (unless `AISSUE_LOG_IN_DEBUG=True`). Set the DSN in the Dokploy env; all Compose services read it.
- **Web:** `aissue.middleware.AIssueMiddleware` (last in `MIDDLEWARE`) reports unhandled view errors; the `aissue` handler in `LOGGING` reports anything logged with an exception (`logger.exception`, `django.request` 500s).
- **Celery** (`src/celery.py`) and **MCP** (`mcp_server/asgi.py`) never load Django middleware: they call `src/aissue_setup.init_aissue()`. Celery also reports `task_failure` and re-adds the log handler Celery strips from the root logger; MCP wraps the ASGI app in `aissue.asgi.AIssueMiddleware`.
- `AISSUE_RELEASE` = deployed git SHA lets AI analyses read the exact deployed code.

---

## New backend (djast / boilerplate)

### MCP server (Phase 3)

The additive MCP server lives in `src/mcp_server/` and runs as the separate
`mcp` Compose service. The protocol endpoint is `/mcp`; a browser GET receives
the instructions page and MCP clients use Streamable HTTP. The discovery JSON is
`/api/v3/mcp`. Run locally with `cd src && python manage.py mcp_serve` or use
`python manage.py mcp_serve --stdio` for Claude Desktop/Cursor. It calls the
existing transit, Mini Bus, AzoresBus, and weather services in-process and
always resolves the schedule dataset on the server.

Production requires `MCP_ALLOWED_HOSTS=api.saomiguelhub.com,api.saomiguelhub.com:*`.
Add the `/mcp` path route to the MCP service on port 48001 with path stripping;
the web container remains responsible for migrations and static collection.

After promoting `boilerplate/` to root, all commands run from **`src/`**.

### Setup & run

```bash
cd SaoMiguelBus-api
python setup.py
cp src/src/.env.example src/src/.env
cd src
python run.py                    # Django + Tailwind — http://${WEB_HOST}:${WEB_PORT} (default 127.0.0.1:8000)
```

Set ports in `src/src/.env`:

```
WEB_HOST=127.0.0.1
WEB_PORT=8000
DB_PORT=5432
REDIS_HOST=localhost
REDIS_PORT=6379
```

Docker Compose host mappings: `WEB_PORT`, `WEB_CONTAINER_PORT`, `DB_PORT_EXPOSE`, `REDIS_PORT_EXPOSE`.

### Conventions (follow boilerplate)

| Pattern | Location |
|---------|----------|
| Feature toggles | `src/src/settings.py` → `apps = [(name, bool), ...]` |
| Business logic | `<app>/services.py` |
| REST API | `<app>/api.py` + `serializers.py` + `urls.py` |
| Celery tasks | `<app>/tasks.py` — `@shared_task` |
| Secrets | `src/src/.env` |
| Add an app | Toggle + `startapp` — see `boilerplate/src/documentation/docs/6_customization/2_adding_an_app.md` |

### SMB domain apps (to add via toggles)

`tenancy`, `transit`, `analytics`, `consent`, `billing`, `news`, `seismic`, `marketplace`, `trails`, `traffic`, `events`, `weather`, `compat`

**Reuse from boilerplate:** `stripe_payments`, `legal`, `user_management`, `documentation`, `shared`, `theme`

**Disable for SMB:** `app`, `free_tools`, `landing_page`, `blog`

The boilerplate `blog` app stays **off**: its bodies are raw HTML and it ignores future dates. The public blog is `hubblog`. (Its write API is staff-only since any visitor can register an account.)

### Viator tours (`events` app — shipped)

- `GET /api/v3/events/tours`, `GET /api/v3/events/tours/{product_code}` — Partner API proxy, Redis cache 1h; no ORM models.
- Requires `VIATOR_API_KEY` in `src/src/.env` (see `.env.example`: `VIATOR_PARTNER_ID`, `VIATOR_CAMPAIGN`, `VIATOR_DESTINATION_ID`).
- Bootstrap module key: `events` (`tenancy` migration `0010_enable_events_feature_flag`). SDD: `../SaoMiguelBus/SDD/04-api-design.md` §2.4, `09-modules.md` §7.

### Parish weather (`weather` app — shipped)

- `GET /api/v3/weather/parishes`, `GET /api/v3/weather/parishes/{slug}` — Open-Meteo proxy, Redis cache 1h per parish; `Parish` model seeded from `weather/data/parishes_sao_miguel.json`.
- No API key required (optional `OPEN_METEO_BASE_URL`, `OPEN_METEO_TIMEOUT` in `.env.example`).
- Celery beat: `weather.refresh_forecasts` hourly warms cache for all active parishes (one batched upstream call per island).
- Bootstrap module key: `weather` (`tenancy` migration `0011_enable_weather_feature_flag`).

### Marketplace services directory (`marketplace` app — shipped)

Session-owned UGC: providers and reviews use `ModeratedModel.status` (`pending` → staff publish/reject); categories can be user-suggested (`user_suggested`).

**Public:** `GET /api/v3/marketplace/categories`, `GET/POST providers`, `GET/POST providers/{id}/reviews`, session-scoped writes via `X-Session-Id`.

**Superuser moderation (mobile admin):** Token auth + `user.is_superuser` only (not `is_staff` alone).

| Endpoint | Purpose |
|---|---|
| `GET /api/v3/marketplace/admin/queue` | Counts: pending providers, pending reviews, suggested categories |
| `GET /api/v3/marketplace/admin/providers?status=pending` | Paginated admin provider list (private fields) |
| `GET /api/v3/marketplace/admin/reviews?status=pending` | Cross-provider pending reviews |
| `GET /api/v3/marketplace/admin/categories?suggested=1` | User-suggested categories |
| `PATCH /api/v3/marketplace/admin/providers/{id}` | Superuser edit (`is_promoted`, `verified_by_owner`, `status`, …) |
| `PATCH /api/v3/marketplace/admin/reviews/{id}` | Edit rating/text/status |
| `PATCH /api/v3/marketplace/admin/categories/{id}` | Edit name/slug/icon; `approve: true` clears `user_suggested` |
| `POST …/admin/providers/{id}/moderate` | `{action: publish\|reject}` |
| `POST …/admin/reviews/{id}/moderate` | same |

Legacy `POST /api/v3/marketplace/providers/{id}/moderate` and `reviews/{id}/moderate` also require superuser. Django admin remains for bulk ops and category deletion.

Auth: `GET /api/v3/auth/me` exposes read-only `isSuperuser` for the Expo client.

### PDL Mini Bus (`minibus` app — shipped)

Urban Ponta Delgada network (lines A–D), separate from interurban `transit`. Read-only catalog + PDF/SVG documents sourced from [pdlminibus.pt](https://pdlminibus.pt).

- `GET /api/v3/minibus/lines`, `/lines/{slug}`, `/tariffs`, `/documents`, `/schematic`, `/network`
- `GET /api/v3/minibus/route?origin=&destination=` — origin→destination journey search over line stops + name-matched interchanges (schedule-free; legs reserve `departure_time`/`arrival_time` for later schedules). Ranks by fewest transfers, then fewest stops; returns up to 3 journeys.
- `GET /api/v3/minibus/vehicles`, `/vehicles/{tracking_id}` — live AVL proxy to Eleven Systems (`pdl.elevensystems.pt/publicapi`); full upstream payload passthrough (positions, ETAs, route shape). Redis cache age defaults to **10s** (`MINIBUS_TRACKING_CACHE_TTL`); single-flight refresh; stale fallback on upstream errors. Throttled at 60/min per island+session/IP. Response header `X-Minibus-Tracking-Cache: hit|miss|stale`.
- `GET /api/v3/minibus/offline-bundle`, `/offline-bundle/version` — single snapshot (lines + tariffs + network stops + line image URLs) for ungated offline caching on the mobile app
- Network stops include `external_id`, `latitude`, `longitude` (merged from `minibus/data/stops_registry_sao_miguel.json` via `python minibus/data/merge_coordinates.py` or `manage.py merge_minibus_coordinates`). Offline cache key suffix `v3` invalidates stale Redis entries after coordinate deploy.
- `GET /api/v3/minibus/documents/{slug}/file` — streams PDF/SVG/PNG (not raw `/media/` URLs)
- Seed: `minibus/data/catalog_sao_miguel.json`; binaries via `python manage.py import_minibus` (also runs on deploy in `runserver.sh`). Until media import completes, bundled files under `minibus/data/source/` are streamed as fallback.
- Bootstrap module key: `minibus` (`tenancy` migration `0013_enable_minibus_feature_flag`)
- Expo module linked from Buses (`transit`) promo card + profile info row

**Live tracking env (Dokploy Environment tab / `src/src/.env`):**

| Variable | Default | Purpose |
|----------|---------|---------|
| `MINIBUS_TRACKING_BASE_URL` | `https://pdl.elevensystems.pt/publicapi` | Upstream AVL root |
| `MINIBUS_TRACKING_PROXY_KEY` | (empty) | Optional `X-Tracking-Proxy-Key` for Tailscale Pi proxy |
| `MINIBUS_TRACKING_CACHE_TTL` | `10` | Cache age in seconds (primary tuning knob) |
| `MINIBUS_TRACKING_STALE_GRACE` | `60` | Serve last good snapshot on upstream failure |
| `MINIBUS_TRACKING_TIMEOUT` | `10` | Upstream HTTP timeout (seconds) |
| `MINIBUS_TRACKING_LOCK_TTL` | `5` | Single-flight lock while refreshing |

Restart the web container after changing `MINIBUS_TRACKING_CACHE_TTL`.

**Cloudflare / datacenter egress:** If upstream returns 403 from Hetzner, see `src/minibus/docs/tailscale-tracking-proxy.md` (Tailscale Raspberry Pi reverse proxy + `MINIBUS_TRACKING_BASE_URL` override). Long-term fix: Eleven Systems IP allowlist for API servers.

### Analytics reporting + stats dashboard (`analytics` app — shipped)

Read-side, **AUTH_KEY-protected** endpoints (via `X-Auth-Key` header or `?key=`) that aggregate stored analytics. v3 endpoints are tenant-scoped (`X-Island`); legacy ones are global.

| Endpoint | Purpose |
|---|---|
| `GET /api/v3/analytics/reports/overview` | v3 `AnalyticsEvent`: totals, time series, breakdowns (module, event_type, platform, locale) |
| `GET /api/v3/analytics/reports/events` | v3 raw events — paginated + filterable |
| `GET /api/v3/analytics/reports/properties` | v3 `properties` JSON: auto-discovered per-key top values + origin→destination routes (most-searched data). `?prop=` for one key |
| `GET /api/v3/analytics/reports/meta` | v3 distinct filter values + date bounds |
| `GET /api/v3/analytics/reports/legacy/overview` | legacy `Stat`: totals, series, breakdowns (request, top routes/origins/destinations, platform, language, day type, time of day) |
| `GET /api/v3/analytics/reports/legacy/events` | legacy raw stats — paginated |
| `GET /api/v3/analytics/reports/legacy/meta` | legacy distinct filter values |

- Params: `start`, `end` (`YYYY-MM-DD`), `interval` (`hour\|day\|month`, auto by range), `page`, `page_size`, plus per-source filters (`module`, `event_type`, `platform`, `locale` / `request`, `language`).
- Logic: `analytics/services_reporting.py`; views: `analytics/api_reporting.py`.
- **Ingest validation (v1):** `POST /api/v3/analytics/events` runs `analytics/event_registry/` for `module=minibus` only — unknown keys stripped, invalid rows increment `dropped`. Schema: `analytics/event_registry/minibus.py`. Other modules pass through until registered. Client live helpers: `../SaoMiguelBus/features/minibus/lib/live-analytics.ts` (+ pure prop builders in `live-analytics-props.ts`; SDD `06-analytics-tracking.md` §2).
- `CORS_ALLOW_HEADERS` allows `x-auth-key` / `x-api-key` so the static dashboard can call cross-origin.
- **Dashboard:** `docs/` — zero-build umami-style HTML/CSS/JS for GitHub Pages (Settings → Pages → `/docs`). Tabs for Hub (v3) / Legacy, date-range presets, time-series chart, breakdowns, paginated table. Connection config (API base, AUTH key, island) lives in browser `localStorage`. See `docs/README.md`.

### Multi-leg journey search (`transit` — shipped)

`GET /api/v3/transit/journeys?origin=&destination=&day=&start=[&dataset=]` — direct rides **and** one-transfer itineraries in one payload. Same params as `/transit/search`.

- Returns `{origin, destination, maxTransfers, journeys: [{id, transfers, start, end, durationMinutes, waitMinutes, typeOfDay, legs}]}`. `legs` alternates `kind: "ride"` and `kind: "transfer"`; ride legs carry `tripId`, `route`, `board`/`alight` (with `sequence`), a trimmed `stops` list, and `boarding`/`alighting` pole refs when upstream gave them (omitted, never null, on `legacy`).
- **`maxTransfers=0`** restricts the answer to a single bus, for riders who will not change. Clamped to `[0, 1]`; a malformed value falls back to the default rather than 400-ing a search. The transfer scan is skipped entirely, not computed and filtered.
- When `maxTransfers=0` returns **nothing**, the response also carries **`transfersAvailable`** — how many itineraries a change *would* find. That is what lets the app say "no direct bus, but 4 journeys with one change" and offer them, instead of guessing. Costs one extra scan, only on a request that would otherwise answer "nothing"; absent whenever there is no honest number.
- **A village name always means every stop in the village**, also when one stop has exactly that name (`Ponta Garça` and five others). Naming a landmark, `Ponta Garça (Igreja)`, means that one stop. The rule is `build_area_index`, mirrored by `groupStopsIntoAreas` in the webapp and the app and pinned against the same fixture in all three: change them together.
- **"Did you mean ...?"** — when `/transit/journeys` or `/transit/search` finds nothing AND a name was not recognised, the payload carries `suggestions: {origin?: string[], destination?: string[]}` (up to 3 names search accepts, best first). The key is absent otherwise, so "no bus between these two real places" stays that. `transit/services/name_match.py` holds the split: the same name written another way ("ponta delgada hospital", "chá gorreana") resolves silently as the LAST step of `resolve_stop_ids`; a different-but-close name is only ever suggested. `SYNONYMS` there is for facts, not guesses.
- **`/transit/search` is otherwise unchanged.** Shipped builds have no leg concept and would render a two-bus journey as one bus, so only clients that understand `legs` call the new endpoint.
- Bounded at **one transfer** (`transit/services/journeys.py`) — the network is hub-and-spoke through Ponta Delgada, so a second change buys almost no real journeys.
- A change is allowed at the same stop or one within `TRANSFER_RADIUS_M` (250 m), costing `MIN_TRANSFER_MINUTES` (5) plus walking time — `transit/services/transfer_points.py`. Same-line "transfers" are never emitted (that is one bus continuing).
- Ranked by departure, then arrival, then transfers; journeys another beats on **all three** axes are pruned, so a slow two-bus itinerary never sits beside the direct bus that wins. Transfer results capped at 12; direct results uncapped.
- Dominance alone is not enough, so a **wait rule** also applies: at most 3x the time actually spent riding, and never over 300 minutes. Tuned against real data — Saturday's only Capelas→Furnas connection waits 241 minutes and Sunday's 136, and both must survive.
- A search from somewhere to **itself** returns nothing, and a leg whose **clock runs backwards** is never offered (see below).
- Transfer legs carry **`slackMinutes`** (wait minus walk — what is actually left once the rider has walked over) and **`tight`** (slack below `TIGHT_TRANSFER_MINUTES`, 30). Judged on slack rather than the raw wait because a 12-minute wait with a 9-minute walk leaves three minutes. On real weekday data this flags ~59% of transfer legs; tune the constant in `transit/services/transfer_points.py` and `lib/transfer-points.ts` together.

### Route geometry / maps (`transit` — slice 1 shipped)

`azoresbus.ExternalJourney.shape` holds a Google-encoded polyline per trip, written by the schedule importer since day one and previously read by nothing. Measured: ~916 points over 36 km at a 24 m median vertex gap — real road-following geometry.

- `GET /api/v3/transit/trips/{id}/geometry?from=&to=` — the trimmed `shape` for one ride plus that segment's stops with **exact pole** lat/lon (`external_stop`), not `Stop` centroids (a centroid is the average of every pole sharing a name and can sit mid-road). `from`/`to` are `board.sequence`/`alight.sequence`; junk falls back to the whole trip rather than erroring.
- Deliberately NOT inlined into `/journeys` — a polyline per leg per result would add tens of KB for maps that mostly never open. Same list/detail split `trails` already makes.
- `transit/services/geometry.py` `trim_shape` projects the board/alight poles onto the polyline and slices. It returns `''` — draw nothing — when the shape is missing, implausible, or more than `MAX_STOP_TO_SHAPE_KM` (500 m) from the stops. **A wrong line is worse than no line.**
- **AzoresBus only, by construction.** Legacy has no shape and no pole, so it returns no geometry and the app offers no map. There is no straight-line fallback: legacy's 108 village-level stops would draw a 12.9 km line from Vila Franca to Furnas straight through the caldera.
- `leg.stops[]` in `/journeys` gained `stopId` (and nothing else) so a stop row can deep-link without re-matching by name.
- **Check the data before trusting a map:** `python manage.py report_route_geometry` reports coverage and decodes a sample (off-island / degenerate shapes are counted separately).
- One polyline codec for both networks: `shared/geo.py` `decode_polyline` / `encode_polyline`; `minibus/services_route_shapes.py` re-exports it. Client mirror is `lib/polyline.ts`; Python-encode → TS-decode round trip is verified.

### Stop pages and line geometry (`transit` — slices 2–3 API shipped)

- `GET /api/v3/transit/stops/{id}` — one stop: every **pole** (`code` + exact lat/lon, so a rider knows which side of the road), the lines that serve it, and the next departures with `headsign`. Departures resolve through the **same `eligible_trips`** search uses, so a stop page can never promise a bus `/journeys` would refuse to plan. `day`/`start` accept the same shapes as `/search`. Legacy answers with `poles: []`.
- **`headsign` is not a destination.** Upstream's journey `name` holds a time range on the live API ("08:00 » 08:50"), so departures also carry **`destination`** — the trip's final stop by `sequence` (never by clock; a night trip wraps). Show `destination`, not `headsign`.
- `GET /api/v3/transit/lines/{code}/shape` — a whole line end to end: one path and ordered stop list per direction. The **longest** decoded shape wins per direction, because short trips are the ones that turn back early or skip a seasonal branch. Empty on legacy.

### AzoresBus timetable accuracy (`azoresbus/services_sync.py`)

- **A fetched date answers exactly what the operator answered.** Each sync reads every day of the next 14 (plus a term week, a July week, the next holidays and two probes). Patterns are inferred from the weeks only; every fetched date then gets `ServiceException` rows where the pattern is wrong. This is what makes 1 January empty (the operator runs nothing, not a Sunday) and school breaks right.
- **Withdrawn journeys are retired**, not deleted: their trip moves to the `svc_retired` pattern (no weekdays). Only a full run whose `evaluate_retirement` passes may do it; a journey that is listed again comes back with its id and votes.
- **Clients should send a date** (`day=2027-01-01`), never `weekday|saturday|sunday`: a day type cannot express a holiday without buses. Old clients still work; the type is read on the next such date.
- **The task has its own 90-minute limit.** The global 30-minute Celery limit would kill a full run. Keep `SYNC_TIME_LIMIT < SYNC_LOCK_TTL`.
- Bump `RULES_VERSION` when a change makes stored rules wrong: the next deploy (or the staleness check on `/journeys`) then queues a full sync.

### Trail closures (`trails/alerts_sync.py`)

- `trails.sync_alerts` reads the official list (trails.visitazores.com/en/alerts) every 3 hours. `Trail.status`: `closed`, `maintenance`, `not_listed`, or empty. `not_listed` never means open or safe. A page we cannot parse raises and keeps the stored statuses.
- A closed trail's description starts with a notice, so app versions that do not know `status` still show it.

### AzoresBus live tracking (`azoresbus` — shipped)

Proxy of the Eleven Systems AVL feed at `azb.elevensystems.pt/api` (same vendor as PDL MiniBus, different host). Flag: `Island.feature_flags.azoresbus.trackingEnabled`. Three answers, deliberately distinct: flag off → 503 `tracking_disabled`; upstream down → 502 `tracking_unavailable`; nobody in service → 200 and empty. Empty at 03:00 is correct, not an error.

- `GET /api/v3/azoresbus/vehicles`, `/vehicles/{id}`, `/routes`, `/stops/{id}/arrivals`, `/tracking/health` — fleet, detail with live ETAs, catalogue, inbound buses per stop, probe. The list carries no line; `services_route_index.py` sweeps details in the background and attaches `route` + `journeyId` per vehicle.
- `GET /api/v3/azoresbus/trips/live?tripIds=1,2` — **the live bus for a tracked trip.** Joins `Trip` → `ExternalJourney.external_id` → the route index's `journeyId` → vehicle, then re-reads that vehicle's detail and requires its `journey.id` to agree (the index lags a few minutes at journey changeover; a wrong bus is worse than none). Per trip: `state` `live` | `not_found` | `unsupported` (no upstream journey — legacy dataset) and a `vehicle` with `position`, `delaySeconds`, `currentStopSequence` (same sequence space as `StopTime.sequence`), `nextStop {sequence,name,stopId,dueInMinutes}`, `upcomingStops` (the same shape, one entry per remaining stop — `nextStop` is `upcomingStops[0]`, kept for existing callers), `capturedAt`, `stale` (detail unreadable: position real, progress unknown). Max 5 ids. Logic: `azoresbus/services_trip_live.py`.

### Cross-operator live vehicle counts (`transit` — shipped)

`GET /api/v3/transit/live-counts` — the number of live buses for AzoresBus and PDL MiniBus, **read-only against a shared cache, never a vendor call by itself**. Response: `{azoresbus: {status, vehicles, recordedAt}, minibus: {...} | null, ttlSeconds}`. `status` is `ok` | `unavailable` | `disabled` (AzoresBus flag off) | `unknown` (nothing recorded, or it expired); `minibus` is `null` when that app is not installed.

The hub screens (transit tab, PDL MiniBus tab) call only this endpoint for their "Ao vivo" subtitle and grey/enabled state — they no longer probe `/tracking/health` themselves. The count is instead recorded as a **side effect** of any real vendor fleet fetch elsewhere: the live map's polling of `/vehicles`, or either operator's health probe (`shared/live_counts.py`, called from `azoresbus/services_tracking.get_fleet` and `minibus/services_tracking.get_fleet_tracking` / `_probe_tracking_health`). A cache HIT still re-records, but timestamped with the underlying fetch's own time, not "now" — a hit must not look fresher than the snapshot behind it.

Exception, so a quiet island still shows a number: if a record is `unavailable` or a recorded `0` **and** it is 06:00–18:59 in Atlantic/Azores, the endpoint makes exactly one real vendor call per operator through the existing cached fleet path. A **completely missing** record (first deploy, a Redis flush — nothing cached for this operator at all) refreshes regardless of time of day: AzoresBus is kept warm around the clock by its own background route-index sweep, but MiniBus has no equivalent, so waiting for daytime could mean an all-night blank hub after a deploy for no reason. Either way it is gated by a 5-minute "already tried" marker (set regardless of outcome) so concurrent hub requests can't each trigger their own, and outside that exception a stale/empty record is simply served as-is. Vendor failures during this top-up are recorded as `unavailable` — this endpoint never returns a 5xx over a tracking problem.

- Env: `LIVE_COUNT_TTL` (1800s, clamp 60–21600) — how long a record stays valid before reading back as `unknown`.
- Throttled at 60/min per island+session/IP (`LiveCountsThrottle`).

### iOS Live Activity push (`azoresbus` — shipped)

The Uber-style live trip bar's iOS half. A Live Activity cannot poll while the app is suspended, so the server pushes it fresh content over raw APNs — **not Expo push**, which does not proxy the `liveactivity` push type.

- `POST /api/v3/azoresbus/live-activities` — `{pushToken, environment, activityKey, legs:[{tripId,startsAt,endsAt}], expiresAt}` → 201. Re-registering the same `pushToken` updates the row (a relaunch, a language change) rather than duplicating it; a previously-ended registration is revived. Max 5 legs. Gated by `trackingEnabled`, same 503 as every other azoresbus endpoint.
- `DELETE /api/v3/azoresbus/live-activities/<push_token>` → 204. Marks `ended_at` rather than deleting — the beat task still owes the activity a final `event: "end"` push so the card dismisses itself instead of sitting frozen until Apple's own ceiling expires it. Idempotent: an unknown or already-ended token is not an error.
- Model: `LiveActivityRegistration`. Stores no personal data — a push token, trip ids and times, nothing that identifies a person.
- Beat task `azoresbus.push_live_activities` (every minute, `azoresbus/tasks.py`, registered by `migrations/0004_periodic_task_live_activities.py`): for each unexpired registration, picks the current leg by clock (`services_live_activity_push.current_leg`, mirroring `currentLegIndex` in the app and `LiveTripPoller.kt` in the Android module), calls the same `live_for_trips` the `/trips/live` endpoint uses, and pushes a content-state built by `snapshot_from_live_row` — one implementation of "what does a live row mean" per language (TypeScript, Kotlin, Python), kept in step by hand. Sends `event: "end"` once the last leg's `endsAt` plus grace has passed. Lock-guarded (`PUSH_LOCK_KEY`/`TTL`) so a slow run cannot overlap the next tick.
- `azoresbus/apns.py` — ES256 provider-token auth (`APNS_KEY_ID`/`APNS_TEAM_ID`/`APNS_KEY_P8`/`APNS_BUNDLE_ID` env, see `.env.example`), cached ~45 min (Apple accepts a token for about an hour and rate-limits minting one to roughly once per 20 min). `httpx[http2]` — the one HTTP/2 dependency in this codebase, since raw APNs requires it and `requests` cannot speak it. A `410`/`400 BadDeviceToken` response is terminal and ends the registration; anything else just increments `failure_count` and is retried next tick.
- ActivityKit rejects a push over 4KB — `live_activity_payload` builds `{"aps": {"timestamp", "event", "content-state"}}` and nothing larger.
- **Verify the join before trusting it:** `python manage.py report_live_journey_match` counts vehicles whose live journey id resolves to a trip. Run during service hours.
- Env: `AZORESBUS_TRACKING_CACHE_TTL` (60s), `AZORESBUS_TRACKING_ROUTE_INDEX_TTL` (180s), `AZORESBUS_TRACKING_SWEEP_INTERVAL` (30s), `AZORESBUS_TRIP_LIVE_DEADLINE` (4s, clamp 1–20).

### Backwards timetable rows (`transit` — fixed)

Legacy line 206 reaches sequence 12 at `08h20` and sequence 13 at `08h10`, with no `day_offset` to explain it. Sequence order cannot catch this — the sequence *is* in order, only the clock disagrees — so `matcher.valid_pairs` now requires the ride to advance in absolute minutes as well.

This fixes `/api/v3/transit/search`, `/api/v2/route` and `/api/v1/route`, which had shipped those rows for years as "departs 08h20, arrives 08h10" (3 of 37 rows on one measured Ponta Delgada query). Genuine overnight legs (`23h50` → `00h40` with `day_offset` 1) still advance and are kept. The search golden snapshot is unchanged, so no correct behaviour moved.
- The Expo client mirrors this scan offline in `lib/journey-search.ts` — the two must agree, same reasoning as `matcher.py`.

### Madeira archipelago tenants (`tenancy` / `trails` / `atlas` — content built, not deployed)

Four extra tenants — `madeira`, `porto-santo`, `desertas`, `selvagens`, all
`archipelago="Madeira"`, `Atlantic/Madeira` — feeding a **separate** paid app
(`../SaoMiguelHub-Tools/Madeira-OfflineMap`). The nine Azores tenants and every existing
client are unchanged: Azores stays the default everywhere it already was.

- Seeds: `tenancy/0021_seed_madeira_islands`, `weather/0005_seed_madeira_parishes` (53 Madeira
  + 1 Porto Santo parish, from OSM administrative relations). Desertas and Selvagens get
  `trails`/`weather` off — they have no published routes and no forecast locations, and
  substituting another island's forecast would be a lie.
- **Trail provider dispatch** (`trails/services.py` `is_madeira`): Madeira tenants use
  `trails/madeira_sync.py` and never call Visit Azores or the `dados.gov.pt` PIT dataset
  (an Azores regional dataset — importing it under a Madeira tenant files Azores POIs there).
  `trails_attribution()` follows the active island's archipelago.
- **Trail content**: identity, official page and access status come from the
  [Visit Madeira hiking index](https://visitmadeira.com/en/what-to-do/nature-seekers/activities/hiking/)
  (`trails/data/madeira_official_routes.json`); geometry comes from matched OSM route
  relations (`trails/data/madeira_route_geometry.json`, refreshed by
  `scripts/fetch_madeira_route_geometry.py`). 40 routes, all matched. A route with missing,
  malformed or out-of-bounds geometry is **skipped and its stored trail left untouched**.
  Descriptions carry the status *as read on the snapshot date* plus the official URL, because
  Madeira closes and reopens PR routes constantly.
- **Distances are summed per line.** `services._line_length_km` flattens a MultiLineString and
  measures through the gap between parts; an OSM route relation is dozens of ways, so it read
  a Madeira PR as 11.6 km instead of 2.2 km. `madeira_sync._route_length_km` is the correct
  one. A route OSM maps as several signed variants reports no distance at all.
- **`atlas/data/area_bounds.json`** makes island ownership explicit for keys listed there,
  replacing nearest-island-centre. Needed because Ponta de São Lourenço's islets are closer to
  the Desertas centre than to Madeira's, so OSM POIs on a Madeira headland imported into an
  uninhabited nature reserve. Azores keys are deliberately absent and keep nearest-centre.
- **`build_seed_db --islands madeira,porto-santo,desertas,selvagens --without-trails`** builds
  a product-scoped seed. Without `--islands` a Madeira build bundles all nine Azores islands.
  Without `--without-trails` the seed carries trail rows at real revisions, and the Expo client
  only attaches a bundled GPX to a trail still at revision 0 — so every seeded trail ships with
  no offline track. Both apps ship trails in a release pack, not the seed.

```bash
cd src
for k in madeira porto-santo desertas selvagens; do python manage.py fetch_osm_extracts --island $k; done
python manage.py sync_trails --island madeira      # and porto-santo
for k in madeira porto-santo desertas selvagens; do
  for s in osm curated trails; do python manage.py import_atlas --source $s --island $k; done
done
python manage.py build_seed_db --islands madeira,porto-santo,desertas,selvagens --without-trails
```

Current content: 6,779 / 320 / 14 / 11 POIs and 37 / 3 / 0 / 0 trails, none outside its area
box. **Release seeds must be built from the deployed API** — the seed carries each island's
revision counter as the client's starting sync cursor, and `build_seed_db` refuses a non-Postgres
source without `--allow-non-production` for exactly that reason.

**Deploying this (what changes for the Azores side):**

- The only behaviour change for existing clients: an **explicit unknown island** on
  `/api/v3/atlas/`, `/trails/` or `/weather/` now returns 400 instead of silently serving
  São Miguel. Valid keys, no header, a blank header and odd casing all behave exactly as
  before, and every other v3 path keeps the old fallback.
- `runserver.sh` runs `bootstrap_atlas`, which does the **first-time Madeira import on the
  first deploy only** — about 25–30s (11,236 OSM elements → 6,773 POIs). It catches per
  importer and exits 0, so it cannot fail the deploy. Later deploys skip it.
- Island rows are ordered by name, so **'Madeira' sorts before 'São Miguel'** in every
  `for island in Island.objects.filter(...)` loop. `weather.refresh_forecasts`,
  `atlas.import_all_sources` and `atlas.enrich_pois` had no per-island guard, so one Madeira
  failure would have skipped São Miguel entirely; all three now isolate per island and
  report `failed`. The remaining loops are either feature-flag guarded or no-ops for a
  tenant with no rows.
- `weather.refresh_forecasts` now also warms 54 Madeira/Porto Santo parishes each hour —
  new outbound Open-Meteo calls, batched one request per island.
- **`build_seed_db` with no `--islands` now yields 13 islands, not 9.** Nothing runs it
  automatically (`atlas.build_seed_db` is not beat-registered), but an Azores seed built by
  hand must now pass its nine keys explicitly.
- `atlas.enrich_pois` is beat-enabled daily and would now see Madeira's ~7k standard-tier
  POIs. It is a no-op today because `ATLAS_ENRICHMENT_PROVIDER` is unset; set it and Madeira
  sorts first, so budget it accordingly.

Tests: `atlas/tests/test_madeira_isolation.py`, `atlas/tests/test_madeira_osm_ownership.py`,
`atlas/tests/test_seed_db_island_filter.py`, `trails/tests/test_madeira_sync.py`,
`trails/tests/test_sync_trails_command.py`, `atlas/tests/test_task_island_isolation.py`,
`weather/tests/test_refresh_isolation.py`.

`pytest.ini` now also collects `atlas/tests`, `trails/tests` and `tenancy/tests` — they
existed but a bare `manage.py test` never ran them. `marketplace/tests` and `seismic/tests`
stay out: each has one failure that predates this work (an Island the 0017 seed already
creates; a seismic time-window assertion).

### Public blog (`hubblog` app — shipped)

The blog of saomiguelbus.com. Posts are written and scheduled in the SousaDev blog hub (spec:
https://api.sousadev.com/api/v1/blog/guide/, Part 1); this app keeps a copy and renders the pages.
The webapp's nginx proxies `/blog…`, `/en/blog…` and `/api/blog-hub/sync` here, so visitors only
see `saomiguelbus.com`.

| URL | What |
|---|---|
| `POST /api/blog-hub/sync` | Signed ping from the hub; syncs before answering (503 = no key, 401 = bad signature, 500 = the reason) |
| `/blog`, `/blog/<slug>`, `/blog/tag/<tag>`, `/blog/rss.xml` | Portuguese (main language) |
| `/en/blog…` | The same in English; a post without English is a 404 there |
| `/blog/sitemap.xml` | Every live post in every language |

- **Env:** `BLOG_HUB_KEY` (secret; empty = sync off), `BLOG_HUB_URL`. By hand:
  `python manage.py sync_blog_hub` (not in `runserver.sh`: a hub outage must not block a deploy).
- **Scheduled posts are in the database before their time.** Every public read must start at
  `BlogPost.objects.live()`. A 404 is sent with `no-store`; there is no server cache to clear.
- **Never edit posts here:** the hub overwrites them, and the admin is read-only. `hub_id` is a
  post's only identity; its slug can change until it is live.
- **Public URLs come from `settings.PROJECT_URL`** (`hubblog.locales.absolute`), never from the
  request, whose host is the API's. CSS is inline because static files are not on that domain.
- Not tenant-scoped: the paths are in `TenantMiddleware`'s non-tenant prefixes.
- Bodies are Markdown without raw HTML (`hubblog/markdown.py`: only http, https, mailto and
  relative links).
- **Umami** (`templates/hubblog/_tracking.html`): same website, consent rules and `localStorage`
  keys as the webapp, whose banner is shown here too for visitors who have not chosen. Events:
  `blog-scroll` (25/50/75/100 %), `blog-read` (75 % and at least half the estimated reading time),
  `blog-post-open`, `blog-link-click`, `blog-cta-click`, `blog-filter`, `blog-page-change`,
  `blog-nav-click`, `language-switch`. New links need a `data-umami-event` (a test checks it).
  Settings: `UMAMI_WEBSITE_ID` (`off` disables), `UMAMI_DOMAINS`.
- Tests: `python -m pytest hubblog/tests`.

### Legacy data import

```bash
cd src
python manage.py migrate
python manage.py import_legacy --legacy-db sqlite:///../legacy/src/db.sqlite3 --island sao-miguel
python manage.py migrate_legacy stops          # single step, re-runnable
python manage.py validate_legacy_parity
```

### Webapp drop-in deploy (compat API)

The new backend exposes the **same URLs** the legacy webapp calls. Point `api.saomiguelbus.com` here after import:

| Webapp calls | Compat handler |
|---|---|
| `GET /api/v2/stops` | ✓ |
| `GET /api/v2/webapp/load` | ✓ |
| `GET /api/v2/route` | ✓ |
| `POST /api/v2/like\|dislike/<id>` | ✓ |
| `GET /api/v1/gmaps` | ✓ (needs `GOOGLE_MAPS_API_KEY`) |
| `POST /api/v1/stat` | ✓ |
| `GET /api/v1/ad`, `POST /api/v1/ad/click` | ✓ |
| `POST /api/v1/subscription/verify/` | ✓ (verifies only; creating a subscription needs `LEGACY_SUBSCRIPTION_CREATION_CODE`, off by default) |

Required env (`src/src/.env`):

```
AUTH_KEY=SMBFj56xBCLc986j6odk3AK6fJa95k   # hardcoded in webapp JS
GOOGLE_MAPS_API_KEY=<prod key>
DEFAULT_ISLAND_KEY=sao-miguel
CORS_ALLOW_ALL_ORIGINS=True
ALLOWED_HOSTS=api.saomiguelbus.com,127.0.0.1,localhost
```

Production import from legacy Postgres:

```bash
python manage.py import_legacy --legacy-db "$LEGACY_DATABASE_URL"
```

Or from a JSON export (deploy `main-temp`, download, then import):

```bash
# 1. Start export (returns immediately with job_id)
curl 'https://api.saomiguelbus.com/api/v1/export/legacy?key=$AUTH_KEY'

# 2. Poll until status is "completed"
curl 'https://api.saomiguelbus.com/api/v1/export/legacy/status?key=$AUTH_KEY&job_id=JOB_ID'

# 3. Download file
curl -o /tmp/smb_legacy_export.json \
  'https://api.saomiguelbus.com/api/v1/export/legacy/download?key=$AUTH_KEY&job_id=JOB_ID'

python manage.py import_legacy --export-file /tmp/smb_legacy_export.json

# Large export (400MB+): split into batches, then queue on Celery (low memory)
python3 scripts/split_legacy_export.py \
  --input final_smb_legacy_export.json \
  --output-dir smb_export_batches \
  --batch-size 5000
# Or memory-safe from pull checkpoint:
# python3 scripts/split_legacy_export.py --checkpoint-dir final.json.checkpoint --output-dir smb_export_batches

python manage.py import_legacy \
  --export-dir media/legacy_imports/smb_export_batches \
  --essential-only \
  --async

# Monitor: Django admin → Legacy import jobs (current_step, step_reports, errors)
# Cancel stale/failing Celery work:
curl -X POST 'https://api.saomiguelbus.com/api/v1/ops/celery/cancel-all?key=$AUTH_KEY'
# Or: python manage.py cancel_celery_jobs
```

Importer reads: `legacy/src/db.sqlite3`, `legacy/src/data.json`, `legacy/scripts/csv/`, `legacy/scripts/groups.json`, or `--legacy-db` Postgres URL. Never writes to legacy DB.

### Tests

```bash
cd src && python manage.py test
```

### Docker (full stack)

```bash
cp src/src/.env.example src/src/.env
docker compose up -d --build
```

Services: `db`, `redis`, `web`, `celery-worker`, `celery-beat`.

### Dokploy (single web container)

Use the repo-root **`Dockerfile`** — default **`CMD ["bash", "./runserver.sh"]`**. Do **not** override the start command unless you replicate the full sequence below.

On every deploy, `runserver.sh` runs (in order):

1. `collectstatic`
2. `migrate`
3. **`bootstrap_atlas`** — self-heals the atlas category taxonomy and seeds a first-run catalogue for any atlas island with zero POIs (local only, never network)
4. **`import_minibus --island ${DEFAULT_ISLAND_KEY:-sao-miguel}`** — copies bundled PDFs/SVG into `MEDIA_ROOT` (idempotent)
5. `bootstrap_feed_syncs` — **queues** (does not run) the news/seismic/trails syncs onto Celery
6. **`import_atlas --source trails --all-islands`** — reconciles `AtlasTrail` from `trails.Trail` for every atlas island. DB-only, and non-fatal so a bad reconcile can't abort the deploy. Note this runs *before* the queued trails sync finishes, so on a first deploy it reconciles pre-sync data; `trails.services.sync_all_open_data()` propagates to atlas itself once that sync completes.
7. **`bootstrap_minibus_route_shapes --island ${DEFAULT_ISLAND_KEY:-sao-miguel}`** — queues Celery harvest of AVL route polylines when any line is missing stored geometry
8. `bootstrap_azoresbus`
9. `ensure_superuser`
10. Gunicorn

Required env (Dokploy **Environment** tab / repo-root `.env`):

```env
DEFAULT_ISLAND_KEY=sao-miguel
DEBUG=False
DB_HOST=...
DB_NAME=...
DB_USER=...
DB_PASSWORD=...
ALLOWED_HOSTS=staging.api.saomiguelhub.com,api.saomiguelbus.com
```

Optional but recommended: mount a persistent volume on **`/usr/src/app/media`** so imported minibus files survive redeploys. If media is empty, the API still streams from bundled `minibus/data/source/` as fallback.

Celery worker/beat containers use `celery-entrypoint.sh` (migrate only) — they do not need `import_minibus`. Beat runs **`minibus.harvest_route_shapes`** every 30 minutes (Mon–Sat 07:00–19:59 Atlantic/Azores) until all lines A–D have stored polylines in `MinibusLine.route_shapes`.

### Agent tooling (boilerplate)

- `.cursor/commands/` — `/new-app`, `/new-api-endpoint`, `/new-task`, …
- `.cursor/agents/` — `djast-backend-engineer`, `djast-db-migrations-specialist`, …
- `boilerplate/CLAUDE.md` — entry point until promoted to root

### Public timetable pages (`timetables`)

Server-rendered pages for search engines and visitors, proxied by the webapp's nginx to `saomiguelbus.com` like the blog: `/horarios` and `/en/bus` (index), `/<root>/<from>/<to>` (one per town pair), `/horarios/linha/<code>` and `/en/bus/line/<code>`, and `/horarios/sitemap.xml`.

- `timetables/places.py` is the hand-picked list of town pairs. Add a pair only when it has direct buses and people look for it. A pair or line with no buses answers 404 and leaves the index and sitemap by itself.
- Direct buses only, through the same `eligible_trips` as search and the same ride per trip as `/transit/journeys` (first stop in one village to last stop in the other). Each day type is shown for one real, named, ordinary date: holidays and days with their own exceptions are skipped.
- Page data is cached for 3 h; a schedule sync changes the cache key. No model, no migration.
- The frame reuses `hubblog/_style.html` and `hubblog/_tracking.html` (same consent rules).

### RevenueCat webhook (mobile IAP)

- Webhook: `POST /api/v3/billing/webhooks/revenuecat` — auth via `Authorization: <REVENUECAT_WEBHOOK_SECRET>` header.
- Client App User ID format: `smb_user_<django_user_pk>` (`billing.services.REVENUECAT_APP_USER_ID_PREFIX`). Anonymous `$RCAnonymousID:*` events are ignored (no backend entitlement until login transfer).
- Configure in RevenueCat dashboard: webhook URL + secret; enable **transfer purchases to new App User ID** on the client side so anonymous purchases move to `smb_user_<id>` on login.
- Required env: `REVENUECAT_WEBHOOK_SECRET` in `src/src/.env`.
- **Access ends on `EXPIRATION` only.** A `CANCELLATION` means auto-renew was switched off: the row becomes `canceled` and `resolve_entitlement` keeps Premium until `current_period_end`. The one exception is a refund (`cancel_reason=CUSTOMER_SUPPORT`), which ends it at once. `BILLING_ISSUE`, `SUBSCRIPTION_PAUSED` and `PRODUCT_CHANGE` never revoke; a billing grace period extends `current_period_end`. Event types not listed in `billing/services.py` are ignored, never treated as a purchase.

---

## Legacy API

### Run

```bash
cd legacy/src
python3 manage.py runserver 0.0.0.0:${WEB_PORT:-8000}
```

Dev: SQLite at `legacy/src/db.sqlite3` (pre-seeded). Prod: `DATABASE_URL` → Postgres.

### Tests

```bash
cd legacy/src
python3 manage.py test
```

### Legacy caveats

- `psycopg2-binary==2.8.6` incompatible with Python 3.12+ — use `psycopg2-binary>=2.9` after `pip install -r requirements.txt`.
- `DATABASE_URL` unset → SQLite in dev.
- `GOOGLE_MAPS_API_KEY` / `AUTH_KEY` default to dummy values — directions need real keys.
- `ALLOWED_HOSTS` includes `127.0.0.1`.
- `Subscription` model is in **`subscriptions`** app (`db_table='subscriptions'`), not `app`.

### Legacy URL surface (compat must cover)

See SDD `04-api-design.md` §4 — full inventory from `legacy/src/SaoMiguelBus/urls.py`.

---

## Agent docs API (LLM / Cursor)

Machine-readable context and OpenAPI for any agent:

| URL | Purpose |
|-----|---------|
| `GET /api/v3/agent-docs/` | Catalog of docs + OpenAPI links |
| `GET /api/v3/agent-docs/{slug}` | Single doc as JSON (`content` field) |
| `GET /api/v3/agent-docs/{slug}?raw=1` | Plain-text body only |
| `GET /api/schema/` | OpenAPI 3 schema (YAML; add `Accept: application/vnd.oai.openapi+json` for JSON) |
| `GET /api/docs/` | Swagger UI |
| `GET /api/docs/redoc/` | ReDoc |

**Slugs:** `agents-md`, `readme`, `env-example`, `ai-agents-handbook`, `feature-toggles`, `adding-an-app`, `traffic-readme`, `ai-quickstart`. The index also lists external SDD/webapp links.

### AI assistant discovery (`assistant` app — shipped)

The public discovery entry point is `GET /llms.txt`. Its source is
`src/agent_docs/docs/ai-quickstart.md`; update that file when endpoint URLs,
parameters, or response shapes change. `/llms-full.txt` appends an endpoint
reference, `/robots.txt` explicitly allows AI discovery paths, and
`/openapi.json` serves the existing schema as JSON.

| Endpoint | Purpose |
|---|---|
| `GET /api/v3/ai/journeys?from=&to=&date=&time=&lang=&limit=&transfers=&format=` | Real date-resolved journeys, summary, suggestions and website link. `date` accepts `today`, `tomorrow`, or `YYYY-MM-DD`. |
| `GET /api/v3/ai/stops?q=&limit=` | Exact, alias, area, prefix and fuzzy stop suggestions. |

Both AI endpoints use the `ai` DRF throttle scope (`120/min` per IP) and
`request.island` tenant context. Assistant answers and stop lists are cached
for 60 seconds per island. Client-supplied `dataset` is ignored. A stop typo
returns suggestions without silently choosing a line.

Verify with `cd src && DEBUG=True python manage.py test assistant`, then
`DEBUG=True python manage.py test`. Inspect `/llms.txt`, `/robots.txt`, and
`/openapi.json` after deployment; the test suite covers their local shape.

---

## Cross-repo pointers

- **SDD:** `../SaoMiguelBus/SDD/` (or github.com/sousa-dev/SaoMiguelBus/tree/revamp/SDD)
- **Expo client:** `../SaoMiguelBus/`
- **Legacy webapp:** `../SaoMiguelBus-webapp/` (deprecated after cutover)
