# ABOUTME: Tests for the server.py adapter that puts the curator's pictures on the TV through Docent's TV layer.
# ABOUTME: Also checks that the curator routes answer 503 while the curator is not running.
import pytest
from samsungtvws.exceptions import ConnectionFailure, ResponseError

import server
from curator.tv import TvError


@pytest.fixture(autouse=True)
def quick_tv(monkeypatch):
    monkeypatch.setattr(server, "_wake_tv", lambda: None)
    monkeypatch.setattr(server, "TV_RETRY_DELAY", 0)
    monkeypatch.setattr(server, "TV_CONNECT_ATTEMPTS", 1)
    monkeypatch.setattr(server, "TV_RECOVER_GRACE", 0)


async def test_upload_sends_the_image_with_its_matte(mock_tv):
    mock_tv.upload.return_value = "MY_F0001"
    content_id = await server._CuratorTv().upload(b"jpeg-bytes", "modernthin_polar")
    assert content_id == "MY_F0001"
    mock_tv.upload.assert_called_once_with(b"jpeg-bytes", matte="modernthin_polar", file_type="jpg")


async def test_upload_refused_by_the_tv_is_a_tv_error(mock_tv):
    mock_tv.upload.side_effect = ResponseError("no")
    with pytest.raises(TvError, match="refused"):
        await server._CuratorTv().upload(b"jpeg-bytes", "none")


async def test_upload_to_an_unreachable_tv_is_a_tv_error(mock_tv):
    mock_tv.upload.side_effect = ConnectionFailure("off")
    with pytest.raises(TvError, match="Cannot reach"):
        await server._CuratorTv().upload(b"jpeg-bytes", "none")


async def test_upload_without_an_id_is_a_tv_error(mock_tv):
    mock_tv.upload.return_value = None
    with pytest.raises(TvError):
        await server._CuratorTv().upload(b"jpeg-bytes", "none")


async def test_select_shows_the_picture(mock_tv):
    await server._CuratorTv().select("MY_F0001")
    mock_tv.select_image.assert_called_once_with("MY_F0001", show=True)


async def test_select_refused_is_a_tv_error(mock_tv):
    mock_tv.select_image.side_effect = ResponseError("no")
    with pytest.raises(TvError):
        await server._CuratorTv().select("MY_F0001")


async def test_change_matte(mock_tv):
    await server._CuratorTv().change_matte("MY_F0001", "modern_polar")
    mock_tv.change_matte.assert_called_once_with("MY_F0001", "modern_polar")


async def test_delete(mock_tv):
    await server._CuratorTv().delete(["MY_F0001", "MY_F0002"])
    mock_tv.delete_list.assert_called_once_with(["MY_F0001", "MY_F0002"])


async def test_the_routes_answer_503_when_the_curator_is_not_running(client, monkeypatch):
    monkeypatch.setattr(server, "_curator", None)
    response = await client.get("/api/curator/status")
    assert response.status_code == 503
    assert "DOCENT_TV_IP" in response.json()["detail"]
