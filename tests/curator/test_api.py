# ABOUTME: Tests for the /api/curator routes, driven through an in-process ASGI client.
# ABOUTME: Covers status codes, error mapping, settings changes and scheduler nudges.
import pytest
from curator_helpers import RecordingTv
from fastapi import FastAPI
from httpx import ASGITransport, AsyncClient

from curator.api import build_router
from curator.scheduler import Scheduler


@pytest.fixture
async def api(make_curator):
    tv = RecordingTv()
    curator = make_curator(tv)
    await curator.refresh_catalog()
    app = FastAPI()
    app.include_router(build_router(lambda: curator, lambda: None))
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
        yield client, tv, curator


async def test_status_starts_empty(api):
    client, _, _ = api
    body = (await client.get("/api/curator/status")).json()
    assert body["current"] is None
    assert body["catalogue_size"] == 6
    assert body["rotation"] is True


async def test_next_shows_a_work(api):
    client, tv, _ = api
    response = await client.post("/api/curator/next")
    assert response.status_code == 200
    body = response.json()
    assert body["id"]
    assert body["reason"]
    assert len(tv.selected) == 1
    assert (await client.get("/api/curator/status")).json()["current"]["id"] == body["id"]


async def test_show_a_work_by_hand(api):
    client, tv, _ = api
    response = await client.post("/api/curator/show", json={"artwork_id": "harbour"})
    assert response.status_code == 200
    assert response.json()["current"]["id"] == "harbour"
    assert response.json()["reason"] == "chosen by hand"


async def test_show_an_unknown_work_is_a_404(api):
    client, _, _ = api
    assert (await client.post("/api/curator/show", json={"artwork_id": "nope"})).status_code == 404


async def test_show_without_an_id_is_a_400(api):
    client, _, _ = api
    assert (await client.post("/api/curator/show", json={})).status_code == 400


async def test_a_tv_failure_is_a_502_and_shows_in_the_status(api):
    client, tv, _ = api
    tv.fail = True
    assert (await client.post("/api/curator/next")).status_code == 502
    assert (await client.get("/api/curator/status")).json()["last_error"]


async def test_hide_and_unhide(api):
    client, _, _ = api
    status = (await client.post("/api/curator/hide", json={"artwork_id": "harbour"})).json()
    assert status["hidden"] == ["harbour"]
    status = (await client.post("/api/curator/unhide", json={})).json()
    assert status["hidden"] == []


async def test_favorite_and_rotation(api):
    client, _, curator = api
    await client.post("/api/curator/favorite", json={"artwork_id": "harbour", "favorite": True})
    assert curator.tier("harbour") == "s"
    status = (await client.post("/api/curator/rotation", json={"on": False})).json()
    assert status["rotation"] is False


async def test_catalog_and_candidates(api):
    client, _, _ = api
    catalog = (await client.get("/api/curator/catalog")).json()
    assert {w["id"] for w in catalog} >= {"harbour", "wave"}
    candidates = (await client.get("/api/curator/candidates")).json()
    assert candidates["count"] > 0
    assert candidates["works"][0]["chance"] > 0


async def test_settings_can_be_read_and_changed(api):
    client, _, _ = api
    body = (await client.get("/api/curator/settings")).json()
    assert body["config"]["change_time"] == "07:00"
    assert body["rules"]["repeat_days"] == 60
    response = await client.put(
        "/api/curator/settings",
        json={"config": {"change_time": "06:15"}, "rules": {"repeat_days": 30, "seasons": {"winter": "always"}}},
    )
    assert response.status_code == 200
    again = (await client.get("/api/curator/settings")).json()
    assert again["config"]["change_time"] == "06:15"
    assert again["rules"]["repeat_days"] == 30
    assert again["rules"]["seasons"]["winter"] == "always"


@pytest.mark.parametrize(
    "body",
    [
        {"config": {"change_time": "late"}},
        {"config": {"change_time": "07:00+01:00"}},
        {"config": {"change_time": "07"}},
        {"config": {"change_time": "7am"}},
        {"config": {"change_time": 7}},
        {"config": {"latitude": [1], "longitude": 0}},
        {"rules": {"repeat_days": "abc"}},
        {"rules": {"repeat_days": True}},
        {"rules": {"season_mode": "yes"}},
        {"rules": {"palette": "chartreuse"}},
        {"rules": {"no_such_setting": 1}},
    ],
)
async def test_invalid_settings_are_a_422(api, body):
    client, _, _ = api
    assert (await client.put("/api/curator/settings", json=body)).status_code == 422


async def test_changing_settings_reschedules(make_curator):
    curator = make_curator(RecordingTv())
    scheduler = Scheduler(lambda: None, change_time=curator.change_time, now=lambda: None)
    app = FastAPI()
    app.include_router(build_router(lambda: curator, lambda: scheduler))
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
        await client.put("/api/curator/settings", json={"config": {"change_time": "06:15"}})
    assert scheduler._wake.is_set()


async def test_a_different_catalog_url_is_a_422_and_an_unchanged_one_is_accepted(api):
    client, _, _ = api
    different = await client.put("/api/curator/settings", json={"config": {"catalog_url": "https://elsewhere.example"}})
    assert different.status_code == 422
    assert "CURATOR_CATALOG_URL" in different.json()["detail"]
    config = (await client.get("/api/curator/settings")).json()["config"]
    assert (await client.put("/api/curator/settings", json={"config": config})).status_code == 200


@pytest.mark.parametrize("value", ["false", "true", 1, 0, None])
async def test_favorite_must_be_a_real_boolean(api, value):
    client, _, curator = api
    response = await client.post("/api/curator/favorite", json={"artwork_id": "harbour", "favorite": value})
    assert response.status_code == 400
    assert "favorite" in response.json()["detail"]
    assert curator.tier("harbour") == "a"


async def test_favorite_without_the_flag_is_a_400(api):
    client, _, _ = api
    assert (await client.post("/api/curator/favorite", json={"artwork_id": "harbour"})).status_code == 400


@pytest.mark.parametrize("value", ["false", 1, None])
async def test_rotation_must_be_a_real_boolean(api, value):
    client, _, curator = api
    response = await client.post("/api/curator/rotation", json={"on": value})
    assert response.status_code == 400
    assert "on" in response.json()["detail"]
    assert curator.state.rotation is True
