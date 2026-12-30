# ABOUTME: End-to-end test of the daily change against a real Frame TV and the real catalogue.
# ABOUTME: Run it with `pytest -m tv`; it needs DOCENT_TV_IP and a TV already paired with Docent.
import datetime as dt

import pytest

import server
from curator.manager import Curator

REAL_TOKEN_FILE = server.TOKEN_FILE  # the autouse fixtures point TOKEN_FILE at a temporary folder


@pytest.mark.tv
@pytest.mark.network
async def test_the_daily_change_puts_a_catalogue_work_on_the_real_tv(tmp_path, monkeypatch):
    assert server.TV_IP, "set DOCENT_TV_IP (and pair the TV with Docent once) to run the TV test"
    monkeypatch.setattr(server, "TOKEN_FILE", REAL_TOKEN_FILE)
    tv = server._CuratorTv()
    curator = Curator(data_dir=tmp_path, tv=tv, forecast=server._curator_forecast, now=dt.datetime.now)
    await curator.refresh_catalog()

    summary = await curator.next()

    content_id = curator.state.uploads[summary["id"]]
    try:
        current = await server._tv_op(lambda art: art.get_current())
        assert current["content_id"] == content_id
    finally:
        await tv.delete([content_id])
