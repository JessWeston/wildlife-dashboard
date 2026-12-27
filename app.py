from datetime import datetime
from pathlib import Path

from fastapi import FastAPI, Request
from fastapi.responses import HTMLResponse
from fastapi.staticfiles import StaticFiles
from fastapi.templating import Jinja2Templates

from db import IMAGES_DIR, get_conn, init_db

app = FastAPI(title="Wildlife Camera Dashboard")
init_db()

IMAGES_DIR.mkdir(parents=True, exist_ok=True)
app.mount("/images", StaticFiles(directory=str(IMAGES_DIR)), name="images")
templates = Jinja2Templates(directory=str(Path(__file__).parent / "templates"))


def enrich_camera(row) -> dict:
    cam = dict(row)
    days_silent = None
    overdue = False
    if cam.get("last_captured_at"):
        try:
            dt = datetime.strptime(cam["last_captured_at"], "%Y-%m-%d %H:%M:%S")
            delta = datetime.now() - dt
            days_silent = round(delta.total_seconds() / 86400, 1)
            overdue = delta.total_seconds() > 7 * 86400
        except ValueError:
            pass
    cam["days_silent"] = days_silent
    cam["overdue"] = overdue
    return cam


@app.get("/", response_class=HTMLResponse)
def dashboard(request: Request):
    with get_conn() as conn:
        rows = conn.execute(
            """
            SELECT c.*, i.file_path AS latest_file_path
            FROM cameras c
            LEFT JOIN images i ON i.id = c.last_image_id
            ORDER BY c.last_captured_at ASC
            """
        ).fetchall()

    cameras = [enrich_camera(r) for r in rows]
    # Sort overdue cameras first, then by oldest/most recent
    cameras.sort(key=lambda c: (not c["overdue"], c["camera_id"]))

    stats = {
        "total": len(cameras),
        "overdue": sum(1 for c in cameras if c["overdue"]),
        "low_battery": sum(
            1 for c in cameras if c["last_battery_pct"] is not None and c["last_battery_pct"] < 20
        ),
        "low_sd": sum(
            1 for c in cameras if c["last_sd_free_pct"] is not None and c["last_sd_free_pct"] < 15
        ),
    }
    return templates.TemplateResponse(
        "index.html", {"request": request, "cameras": cameras, "stats": stats}
    )


@app.get("/camera/{camera_id}", response_class=HTMLResponse)
def camera_detail(request: Request, camera_id: str):
    with get_conn() as conn:
        cam_row = conn.execute(
            "SELECT * FROM cameras WHERE camera_id = ?", (camera_id.upper(),)
        ).fetchone()
        imgs = conn.execute(
            "SELECT * FROM images WHERE camera_id = ? ORDER BY captured_at DESC LIMIT 200",
            (camera_id.upper(),),
        ).fetchall()

    cam = enrich_camera(cam_row) if cam_row else None
    return templates.TemplateResponse(
        "camera.html", {"request": request, "camera": cam, "images": [dict(i) for i in imgs]}
    )


@app.get("/api/cameras")
def api_cameras():
    with get_conn() as conn:
        rows = conn.execute(
            """
            SELECT c.*, i.file_path AS latest_file_path
            FROM cameras c
            LEFT JOIN images i ON i.id = c.last_image_id
            """
        ).fetchall()
    return [enrich_camera(r) for r in rows]
