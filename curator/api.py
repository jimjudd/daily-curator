# ABOUTME: FastAPI routes under /api/curator: status, next, pick, hide, favourite, rotation, settings.
# ABOUTME: Maps CuratorError and ValueError to HTTP status codes; all logic stays in the Curator class.
from __future__ import annotations

from collections.abc import Callable
from typing import Any

from fastapi import APIRouter, HTTPException

from curator.manager import Curator, CuratorError
from curator.scheduler import Scheduler


def _required(body: dict, key: str) -> Any:
    value = body.get(key)
    if value is None:
        raise HTTPException(400, f"{key} required")
    return value


def _required_bool(body: dict, key: str) -> bool:
    value = _required(body, key)
    if not isinstance(value, bool):
        raise HTTPException(400, f"{key} must be true or false")
    return value


def build_router(
    get_curator: Callable[[], Curator], get_scheduler: Callable[[], Scheduler | None]
) -> APIRouter:
    router = APIRouter(prefix="/api/curator")

    async def run(call):
        try:
            return await call
        except CuratorError as err:
            raise HTTPException(err.status, str(err)) from err
        except ValueError as err:
            raise HTTPException(422, str(err)) from err

    @router.get("/status")
    async def status():
        return get_curator().status()

    @router.get("/catalog")
    async def catalog():
        return get_curator().catalog_list()

    @router.get("/candidates")
    async def candidates():
        return await run(get_curator().candidates_view())

    @router.post("/next")
    async def next_artwork():
        return await run(get_curator().next())

    @router.post("/show")
    async def show(body: dict):
        artwork_id = _required(body, "artwork_id")
        curator = get_curator()
        await run(curator.show(artwork_id))
        return curator.status()

    @router.post("/hide")
    async def hide(body: dict):
        artwork_id = _required(body, "artwork_id")
        curator = get_curator()
        await run(curator.hide(artwork_id))
        return curator.status()

    @router.post("/unhide")
    async def unhide(body: dict):
        curator = get_curator()
        await run(curator.unhide(body.get("artwork_id")))
        return curator.status()

    @router.post("/favorite")
    async def favorite(body: dict):
        artwork_id = _required(body, "artwork_id")
        curator = get_curator()
        await run(curator.set_favorite(artwork_id, _required_bool(body, "favorite")))
        return curator.status()

    @router.post("/rotation")
    async def rotation(body: dict):
        curator = get_curator()
        await run(curator.set_rotation(_required_bool(body, "on")))
        return curator.status()

    @router.get("/settings")
    async def get_settings():
        return get_curator().settings_view()

    @router.put("/settings")
    async def put_settings(body: dict):
        view = await run(get_curator().update_settings(config=body.get("config"), rules=body.get("rules")))
        scheduler = get_scheduler()
        if scheduler is not None:
            scheduler.reschedule()
        return view

    return router
