# Deployment

## Supported today: local, single user

```bash
pip install -r requirements.txt          # Python 3.9+
cp .env.example .env                     # then edit: SEC_USER_AGENT="Milestone Research you@example.com"
cd web && npm ci && npm run build && cd ..
uvicorn backend.main:app --host 127.0.0.1 --port 8000
```

Open **http://127.0.0.1:8000/app**. Use `127.0.0.1`, not `localhost`: on
machines where another server holds IPv6 `[::1]:8000`, `localhost` reaches that
server instead.

`start.sh` starts the backend and the legacy Streamlit app, both on loopback.

### Environment variables

| Variable | Purpose | Default |
|---|---|---|
| `SEC_USER_AGENT` | Contact string SEC requires in the User-Agent header | Generic string; a warning is logged |
| `MILESTONE_ALLOWED_ORIGINS` | Extra allowed browser origins, comma-separated | Only the app's own origins |
| `SEC_ANALYZER_MONITOR` | `off` disables the alert monitor thread | on |
| `SEC_ANALYZER_SCHEDULER` | `off` disables the weekly auto-refresh | on |
| SMTP settings (see `.env.example`) | Email delivery for alerts | Email disabled |

### Keeping it running

Alerts and refreshes run only while the process runs. To keep it up, use a
user-level supervisor such as `systemd --user`, a Windows Task Scheduler
entry, or `pm2`. Back up `sec_analyzer_cache.db`; it holds your follow list
and alerts. Everything else in it can be re-fetched.

### Checks

- `GET /freshness`: age and staleness of each dataset.
- `GET /schedule`: when the scheduler last checked and which jobs are due.
- CI: `.github/workflows/ci.yml` runs the 11 offline test suites and the web build.

## Not supported: hosted or multi-user

Do not expose the app on a network or the internet. It has no
authentication. Hosting requires the work listed in `ROADMAP.md` phase 3, at
minimum:
- accounts and authorisation;
- HTTPS;
- a licensed price feed;
- a real database in place of single-file SQLite for concurrent users;
- background workers separate from the web process;
- backups and monitoring.

No external deployment has been made.
