"""FastAPI app entrypoint. Mounts routes.

Phase 0: webhooks route only. Phase 10 adds cases.py, approvals.py, and
scorecard.py - the dashboard's read/action API - plus the built dashboard
itself as static files, if present (see the mount at the bottom).
"""

import logging
from pathlib import Path

from dotenv import load_dotenv
from fastapi import FastAPI
from fastapi.staticfiles import StaticFiles

# Explicit path: load_dotenv()'s default search can miss the repo-root .env
# depending on how uvicorn is launched (e.g. --app-dir, or from another cwd).
load_dotenv(Path(__file__).resolve().parent.parent / ".env")

logging.basicConfig(level=logging.INFO)

from api.routes import approvals, cases, scorecard, webhooks  # noqa: E402

app = FastAPI(title="Revenue Recovery Agent")
app.include_router(webhooks.router)
app.include_router(cases.router)
app.include_router(approvals.router)
app.include_router(scorecard.router)


@app.get("/health")
def health() -> dict:
    return {"status": "ok"}


# Mounted LAST, at "/", and only if the dashboard has actually been built
# (`npm run build` in dashboard/ -> dashboard/dist/) - a catch-all static
# mount registered before the API routes above would shadow them, and
# development (`npm run dev`, its own dev server proxying to this API)
# doesn't need this mount at all.
_DASHBOARD_DIST = Path(__file__).resolve().parent.parent / "dashboard" / "dist"
if _DASHBOARD_DIST.is_dir():
    app.mount("/", StaticFiles(directory=str(_DASHBOARD_DIST), html=True), name="dashboard")
