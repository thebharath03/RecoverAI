"""FastAPI app entrypoint. Mounts routes.

Phase 0: webhooks route only. Phase 10 adds cases.py, approvals.py, and
scorecard.py - the dashboard's read/action API - plus the built dashboard
itself as static files, if present (see the mount at the bottom).
"""

import logging
import os
from pathlib import Path

from dotenv import load_dotenv
from fastapi import FastAPI
from fastapi.staticfiles import StaticFiles
from starlette.exceptions import HTTPException as StarletteHTTPException

# Explicit path: load_dotenv()'s default search can miss the repo-root .env
# depending on how uvicorn is launched (e.g. --app-dir, or from another cwd).
load_dotenv(Path(__file__).resolve().parent.parent / ".env")

logging.basicConfig(level=logging.INFO)

from api.routes import approvals, cases, ledger, scorecard, webhooks  # noqa: E402

app = FastAPI(title="Revenue Recovery Agent")
app.include_router(webhooks.router)
app.include_router(cases.router)
app.include_router(approvals.router)
app.include_router(ledger.router)
app.include_router(scorecard.router)


@app.get("/health")
def health() -> dict:
    return {"status": "ok"}


# Mounted LAST, at "/" - a catch-all static mount registered before the API
# routes above would shadow them. check_dir=False makes the mount lazy: if
# dashboard/dist/ is built AFTER uvicorn started (`npm run build` in
# dashboard/), files are served on the next request with no restart. If it
# is missing at startup we log a clear warning instead of silently 404ing.
# (`npm run dev` has its own dev server proxying to this API and doesn't
# need this mount.)
_DASHBOARD_DIST = Path(__file__).resolve().parent.parent / "dashboard" / "dist"


class _LazyStaticFiles(StaticFiles):
    """StaticFiles that tolerates a directory that doesn't exist YET: plain
    StaticFiles(check_dir=False) still raises RuntimeError on every request
    while the directory is missing (turning every unknown path into a 500).
    This returns a normal 404 until dist/ appears, then serves it."""

    async def check_config(self) -> None:
        # Starlette runs this once, on the first request, and raises if the
        # directory is missing; skip it until the directory exists.
        if os.path.isdir(self.directory):
            await super().check_config()

    async def get_response(self, path, scope):
        if not os.path.isdir(self.directory):
            raise StarletteHTTPException(status_code=404)
        return await super().get_response(path, scope)


def mount_dashboard(application: FastAPI, dist: Path) -> None:
    if not dist.is_dir():
        logging.getLogger("api.main").warning(
            "dashboard/dist not found at %s - the dashboard will 404 until you run "
            "`cd dashboard && npm install && npm run build` (no restart needed).",
            dist,
        )
    application.mount("/", _LazyStaticFiles(directory=str(dist), html=True, check_dir=False), name="dashboard")


mount_dashboard(app, _DASHBOARD_DIST)
