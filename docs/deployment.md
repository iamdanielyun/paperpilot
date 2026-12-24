# Deployment

The frontend is static and the backend is not, so they live in different
places. This is the whole reason the deployment has two halves.

## Why the backend is not on GitHub Pages

Pages serves static files. It cannot run four long-lived processes, hold a
WebSocket open, keep a Postgres connection, or run a scheduler. The backend
needs all four:

| Process | What it does |
| --- | --- |
| `web` | ASGI: the REST API and the dashboard WebSocket |
| `worker` | Celery: agent runs, order matching, snapshots |
| `beat` | the schedule (two agent runs a day, EOD snapshots, sweeps) |
| `stream` | the single Alpaca market-data connection |

So: the SPA goes to Pages, the backend to Fly.io, and the two talk across
origins.

## The static demo

The Pages build also ships a frozen export of the demo account, so the public
link works with no backend at all:

```bash
cd backend && python manage.py seed_demo --reset && python manage.py export_demo
```

That writes `frontend/public/demo/*.json` through the **same DRF serializers
the live API uses**, so the export cannot drift into a second, parallel set of
shapes. The SPA picks its data source at startup: `?demo=1` forces the export,
`?demo=0` forces the API, and with no `VITE_API_URL` configured it uses the
export.

## Frontend → GitHub Pages

`.github/workflows/pages.yml` builds and deploys on every push to `main` that
touches `frontend/`. Three things have to be right:

**`base`.** A project site is served from `/<repo>/`, so Vite's `base` must
match. The workflow sets `VITE_BASE` from the repository name; set the
`VITE_BASE` repository variable to `/` if you put it behind a custom domain.
React Router's `basename` reads the same value.

**SPA fallback.** Pages has no rewrite rules, so `/runs/12` would 404. The
build copies `index.html` to `404.html`: Pages serves that for any unknown
path, the bundle loads, and the router resolves the URL. `.nojekyll` stops
Pages from eating the `_`-prefixed asset directories.

**Environment.** `VITE_*` values are compiled into the bundle and are public.
Never put a key in one. Set `VITE_API_URL` and `VITE_WS_URL` as repository
variables, not secrets — calling them secrets would imply a privacy the build
cannot give them.

Then: Settings → Pages → Source → **GitHub Actions**.

## Backend → Fly.io

```bash
fly launch --no-deploy
```

```bash
fly postgres create --name paperpilot-db && fly postgres attach paperpilot-db
```

```bash
fly redis create
```

```bash
fly secrets set DJANGO_SECRET_KEY="$(python -c 'import secrets;print(secrets.token_urlsafe(64))')"
```

```bash
fly secrets set ALPACA_API_KEY_ID=PK... ALPACA_API_SECRET_KEY=... OPENAI_API_KEY=sk-...
```

```bash
fly deploy
```

`fly.toml` defines the four processes. **Keep `stream` at exactly one
machine**: Alpaca's free plan allows a single market-data connection. The code
takes a Redis lock with heartbeat renewal so a second instance parks itself
rather than fighting for the socket, but the right number of machines is still
one.

`release_command` runs migrations before the new version takes traffic.

## Making two origins talk

The SPA is on `github.io` and the API is on `fly.dev`. That costs four
settings:

```bash
fly secrets set DJANGO_ALLOWED_HOSTS=paperpilot.fly.dev
```

```bash
fly secrets set CORS_ALLOWED_ORIGINS=https://<user>.github.io
```

- **CORS** — `CORS_ALLOWED_ORIGINS` must list the Pages origin exactly, scheme
  included, no trailing slash.
- **CSRF** — Django checks `CSRF_TRUSTED_ORIGINS` for unsafe cross-origin
  requests; it is derived from the same setting.
- **Cookies** — a session cookie across sites needs `SameSite=None; Secure`.
  Production settings set both, and `SESSION_COOKIE_SECURE` means the API must
  be HTTPS (`force_https` in `fly.toml`).
- **WebSocket** — the handshake is checked by `AllowedHostsOriginValidator`, so
  the Pages origin has to be allowed there too.

The simpler alternative, if you own a domain: put the SPA on `example.com` and
the API on `api.example.com`. Cookies are then same-site, and CORS becomes a
one-line allowance instead of four coupled settings.

## Keeping it inside free tiers

- Fly scales the `web` machine to zero between requests
  (`auto_stop_machines = "suspend"`), so a cold first request is slower.
- `beat` and `stream` are 256 MB machines; `web` and `worker` are 512 MB.
- Agent spend is capped by `AGENT_DAILY_SPEND_LIMIT_USD` (default $2.00) and a
  scheduled task halts runs when the day's spend crosses it.
- The eval suite caches results by scenario and prompt hash, so iterating on
  one scenario does not re-pay for seventy.

## A deploy checklist

1. `pytest` and `npm run build` pass locally.
2. `manage.py makemigrations --check` is clean.
3. `.env` is not committed (gitleaks runs pre-commit and in CI).
4. Alpaca keys begin `PK`, not `AK` — the app refuses to boot on live keys.
5. Pages source is set to GitHub Actions.
6. `CORS_ALLOWED_ORIGINS` matches the deployed Pages URL exactly.
