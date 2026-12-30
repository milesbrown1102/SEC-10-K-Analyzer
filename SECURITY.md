# Security

## Threat model

Milestone is a single-user tool that runs on the owner's machine. The main
threats are:

- **other websites open in the same browser.** A malicious page could read the
  local API or make it act.
- **other devices on the network.**
- **leaking the owner's personal data** through the public repository.

There is no authentication, so the app must not be exposed beyond `127.0.0.1`
until accounts exist (see `ROADMAP.md`).

## Controls in place (verified in `test_api.py` and live, 2026-12-30)

| Control | Where | Verified |
|---|---|---|
| CORS allows only the app's own origins (`127.0.0.1` and `localhost` on ports 8000 and 5173). Add origins with `MILESTONE_ALLOWED_ORIGINS` (comma-separated). | `backend/security.py`, `backend/main.py` | A foreign origin receives no CORS header |
| Cross-site write guard. POST, PUT, PATCH and DELETE are refused (403) when `Origin` is not allowed or `Sec-Fetch-Site` is `cross-site`. This blocks "simple" cross-site requests, which bypass CORS preflight. | `CrossSiteWriteGuard` | 403 on both signals; 200 for same-origin requests and for curl |
| Input validation. Every path, query and body field is pattern- or range-checked (ticker, CIK, date, enum values, list sizes, year ranges). | Pydantic models and `Query` / `Path` in `backend/main.py` | 12 invalid inputs return 422 |
| Static file serving | `/app` | Path traversal, including encoded variants, returns `index.html` |
| Backend and Streamlit bind to loopback only | `start.sh` | Inspected |
| No personal data in tracked files. The SEC contact header comes from `SEC_USER_AGENT` in `.env`, which git ignores. | `backend/sec_utils.py`, `.env.example` | `git grep` finds no email; `.env` is ignored |
| Secrets (SMTP password) come only from the environment | `backend/alerts.py` | Inspected |

## Known gaps

1. **No authentication or authorisation.** Anyone who can reach the port has full control. Keep it on loopback.
2. **The owner's email is in git history** on a public repository. Removing it needs a history rewrite and a force push, which needs the owner's approval. After that, ask GitHub to purge cached views.
3. **No rate limiting.** Job endpoints have in-process single-flight locks, but request rates are not limited.
4. **No dependency audit.** `pip-audit` and `npm audit` are not yet part of CI.
5. **The SQLite cache is unencrypted** on disk. It holds only public SEC data plus the follow list and alerts.
6. **No HTTPS.** Not needed on loopback; required for any hosted deployment.

## Reporting

This is a private project. Report problems to the repository owner through
GitHub.
