from pathlib import Path

from fastapi import APIRouter, HTTPException, Request
from fastapi.responses import FileResponse

from app.settings import LOCAL_HOSTS

ASSETS = Path(__file__).with_name("dashboard_assets")
HEADERS = {
    "Content-Security-Policy": "default-src 'none'; script-src 'self'; style-src 'self'; connect-src 'self'; base-uri 'none'; frame-ancestors 'none'; form-action 'none'",
    "Cache-Control": "no-store",
    "Referrer-Policy": "no-referrer",
    "X-Content-Type-Options": "nosniff",
}
router = APIRouter()


@router.get("/dashboard", include_in_schema=False)
def page(request: Request):
    if request.client is None or request.client.host not in LOCAL_HOSTS:
        raise HTTPException(403, "loopback_required")
    return FileResponse(ASSETS / "index.html", media_type="text/html", headers=HEADERS)


@router.get("/dashboard/{asset}", include_in_schema=False)
def asset(request: Request, asset: str):
    if request.client is None or request.client.host not in LOCAL_HOSTS:
        raise HTTPException(403, "loopback_required")
    if asset not in {"dashboard.js", "dashboard.css"}:
        raise HTTPException(404, "not_found")
    media_type = "text/javascript" if asset.endswith(".js") else "text/css"
    return FileResponse(ASSETS / asset, media_type=media_type, headers=HEADERS)
