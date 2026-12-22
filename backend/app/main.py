# AJ252: This file creates the FastAPI application: it mounts the API and serves the frontend files from frontend/.
from fastapi import FastAPI
from fastapi.staticfiles import StaticFiles  # AJ253: serves the HTML/CSS/JS files so no separate web server is needed.
from .config import FRONTEND
from .api.routes import router
from .api.overlay import router as overlay_router
from .api.takeoff import router as takeoff_router

app = FastAPI(title="Trace PDF")
app.include_router(router)
app.include_router(overlay_router)
app.include_router(takeoff_router)


@app.middleware("http")
async def no_cache(request, call_next):
    # AJ254: Browsers cache the page files heuristically, so after a UI change they kept showing the old screen. Forcing a
    # AJ255: re-check on every load makes the newest HTML/JS/CSS appear on a normal refresh.
    resp = await call_next(request)
    resp.headers["Cache-Control"] = "no-cache"
    return resp

app.mount("/", StaticFiles(directory=str(FRONTEND), html=True), name="frontend")  # AJ256: mounted last so /api/* routes win.
