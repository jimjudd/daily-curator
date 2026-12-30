# ABOUTME: Tests for starting and stopping the curator from server.py, including failure isolation.
# ABOUTME: A curator problem must never stop Docent, and a slow catalogue must never delay startup.
import asyncio
import logging

import pytest

import server


@pytest.fixture
def curator_env(monkeypatch, tmp_path, catalog_dir):
    monkeypatch.setattr(server, "TV_IP", "192.0.2.1")
    monkeypatch.setattr(server, "DATA_DIR", tmp_path / "data")
    monkeypatch.setenv("CURATOR_CATALOG_URL", str(catalog_dir))
    monkeypatch.setattr(server, "_curator", None)
    monkeypatch.setattr(server, "_scheduler", None)
    monkeypatch.setattr(server, "_scheduler_task", None)


async def test_without_a_tv_ip_nothing_starts(curator_env, monkeypatch):
    monkeypatch.setattr(server, "TV_IP", "")
    await server._start_curator()
    assert server._curator is None
    assert server._scheduler_task is None


async def test_a_curator_that_cannot_be_built_does_not_stop_docent(curator_env, monkeypatch):
    def broken(**kwargs):
        raise RuntimeError("corrupt settings")

    monkeypatch.setattr(server, "Curator", broken)
    await server._start_curator()
    assert server._curator is None
    assert server._scheduler_task is None


async def test_stop_cancels_the_scheduler_and_clears_the_globals(curator_env):
    await server._start_curator()
    task = server._scheduler_task
    try:
        assert server._curator is not None
        assert task is not None and not task.done()
    finally:
        await server._stop_curator()
    assert task.cancelled()
    assert server._scheduler_task is None
    assert server._curator is None
    assert server._scheduler is None


async def test_a_catalogue_that_cannot_be_loaded_does_not_stop_the_curator(curator_env, monkeypatch, tmp_path, caplog):
    monkeypatch.setenv("CURATOR_CATALOG_URL", str(tmp_path / "missing"))
    caplog.set_level(logging.WARNING)
    try:
        await server._start_curator()
        task = server._scheduler_task
        for _ in range(20):
            await asyncio.sleep(0)
        assert task is not None and not task.done()
        assert "Daily Curator" in caplog.text
    finally:
        await server._stop_curator()


async def test_an_unexpected_catalogue_failure_is_logged(curator_env, monkeypatch, caplog):
    async def boom():
        raise ValueError("bad json")

    caplog.set_level(logging.WARNING)
    try:
        await server._start_curator()
        monkeypatch.setattr(server._curator, "refresh_catalog", boom)
        await server._load_curator_catalog()
        assert "the catalogue could not be loaded" in caplog.text
    finally:
        await server._stop_curator()


async def test_startup_does_not_wait_for_the_catalogue(curator_env, monkeypatch):
    release = asyncio.Event()

    async def slow_refresh(self):
        await release.wait()

    from curator.manager import Curator

    monkeypatch.setattr(Curator, "refresh_catalog", slow_refresh)
    try:
        await asyncio.wait_for(server._start_curator(), timeout=2)
        assert server._scheduler_task is not None
    finally:
        release.set()
        await server._stop_curator()
