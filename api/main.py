"""FastAPI app entrypoint. Mounts routes.

Phase 0: webhooks route only. Later phases (cases.py, scorecard.py) are
mounted here once they exist (Phase 10).
"""

import logging

from dotenv import load_dotenv
from fastapi import FastAPI

load_dotenv()

logging.basicConfig(level=logging.INFO)

from api.routes import webhooks  # noqa: E402

app = FastAPI(title="Revenue Recovery Agent")
app.include_router(webhooks.router)


@app.get("/health")
def health() -> dict:
    return {"status": "ok"}
