# TregoCon — Tabletop gamers weekend app

Sandbox scaffold (Milestone 1). Stack:
- **Backend:** Python FastAPI (`backend/`) — `/api/health` endpoint live.
- **Frontend:** React + Vite (`frontend/`) — shell that calls the API.
- **DB:** PostgreSQL 16.
- **Proxy:** Caddy (serves SPA + proxies `/api` to backend).

## Run locally (sandbox, LAN only — no TLS)
```bash
docker compose up --build
# open http://<host-ip>:8080
```

## Status
- [x] M1 Scaffold: repo + compose + CI + health endpoint
- [ ] M2 Schema + Event-scoped migrations
- [ ] M3 Auth (register → admin approve → login)
- [ ] M4 Lodging + reservations
- [ ] M5 Event lifecycle (yearly reset)
- [ ] M6 Meals + ledger
- [ ] M7 Games (interactive On-Deck)
- [ ] M8 Config portal
- [x] M9 Notifications (Resend email + Discord announcements; no SMS)
- [ ] M10 Sandbox validation
- [ ] M11 Deploy to Lightsail + play.tregocon.games

Plan: see `/opt/data/.hermes/plans/2026-08-23_tabletop-lodging-app.md`
Live at https://play.tregocon.games (Lightsail, TLS via Caddy/Let's Encrypt)

## Publish and deploy
`.forgejo/workflows/github-deploy.yml` pushes every branch to GitHub
(`vfrdirk/tregocon_games`) for review, after a gitleaks check. Merges to `main`
then deploy: the Lightsail box pulls `main` from GitHub, rebuilds, runs
`app.migrate_edgewood_lodges --apply` (idempotent) and the site is
health-checked. Secrets it needs are listed at the top of the workflow.
Forgejo is the source of truth; don't merge on GitHub.

## Game suggestions (BoardGameGeek)

Posting a game suggests titles as you type and fills in the player count.

- **Titles** come from our own `bgg_games` table, never from BGG while typing. BGG only
  lets signed-in people download its list, so an organizer uploads it in
  **Admin > games** (once before each event is enough). Expansions are left out.
  Don't commit the file: this repo is mirrored to GitHub.
- **Player counts** come from BGG's API the first time a game is picked, then are kept
  for 90 days. Needs the repo secret `BGG_API_TOKEN`.
- With no list, no key, or BGG down, people just type the title.

BGG's terms ask for credit where its data is shown.

## Push notifications (ntfy)

TregoCon runs its own [ntfy](https://ntfy.sh) server at https://ntfy.tregocon.games
(the `ntfy` service in `docker-compose.prod.yml`, config in `ntfy/`). Nothing is
open by default:

| Topic | Who can read | Who can post |
| --- | --- | --- |
| `trego-admin` | organizers, each with their own login | the site |
| `trego-games` | anyone; members subscribe with no account | the site |

The site posts as `tregocon-app` through `comms.push_admin` / `comms.push_games`.
Accounts and rules are applied on every deploy by `ntfy/bootstrap.sh`.

**Subscribing:** in the ntfy app, add the server `https://ntfy.tregocon.games`,
then the topic. `trego-admin` needs a login; `trego-games` doesn't.

**Adding an organizer** (on the box, in `/opt/tregocon`):

```bash
docker compose -f docker-compose.prod.yml exec ntfy ntfy user add <name>
docker compose -f docker-compose.prod.yml exec ntfy ntfy access <name> trego-admin read-only
```

Remove one with `ntfy user del <name>`.
