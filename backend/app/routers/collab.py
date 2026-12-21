"""Collaboration routes (ported from VIT Collab Hub). See docs/COLLAB_PORT.md.

`status_router` is always mounted so the frontend can tell whether to show
collab navigation. Everything on `router` 404s while COLLAB_ENABLED is off.

New collab endpoints go on `router`, and data access goes through app/collab.py.
Use `require_project_member(...)` on any route with a `{project_id}` path param.
"""

from fastapi import APIRouter, Depends

from app.collab import require_collab_enabled
from app.config import settings

status_router = APIRouter()
router = APIRouter(dependencies=[Depends(require_collab_enabled)])


@status_router.get("/collab/status")
async def collab_status():
    return {"enabled": settings.COLLAB_ENABLED, "max_members": settings.PROJECT_MAX_MEMBERS}
