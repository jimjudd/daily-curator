import datetime as dt

import pytest
from curator_helpers import NOW, RecordingTv

from curator.catalog import CatalogSource
from curator.manager import Curator, CuratorError


async def test_next_shows_a_work_and_remembers_it(make_curator):
    tv = RecordingTv()
    curator = make_curator(tv)
    await curator.refresh_catalog()
    summary = await curator.next()
    assert len(tv.uploads) == 1
    assert tv.selected == ["MY_F0001"]
    assert curator.state.current == summary["id"]
    assert curator.state.history == {summary["id"]: NOW.date().isoformat()}
    assert curator.state.uploads == {summary["id"]: "MY_F0001"}
    assert curator.state.last_error is None


async def test_showing_a_work_again_reuses_its_upload(make_curator):
    tv = RecordingTv()
    curator = make_curator(tv)
    await curator.refresh_catalog()
    await curator.show("harbour")
    await curator.show("harbour")
    assert len(tv.uploads) == 1
    assert tv.selected == ["MY_F0001", "MY_F0001"]


async def test_a_new_matte_setting_reaches_a_work_the_tv_already_has(make_curator):
    tv = RecordingTv()
    curator = make_curator(tv)
    await curator.refresh_catalog()
    await curator.show("harbour")
    await curator.update_settings(config={"matte_style": "modern", "matte_color": "polar"})
    await curator.show("harbour")
    assert tv.mattes == [("MY_F0001", "modern_polar")]


async def test_the_upload_carries_the_matte(make_curator):
    tv = RecordingTv()
    curator = make_curator(tv)
    await curator.refresh_catalog()
    await curator.update_settings(config={"matte_style": "modernthin", "matte_color": "polar"})
    await curator.show("harbour")
    assert tv.uploads[0][1] == "modernthin_polar"


async def test_a_tv_failure_leaves_no_history_and_is_reported(make_curator):
    tv = RecordingTv()
    curator = make_curator(tv)
    await curator.refresh_catalog()
    tv.fail = True
    with pytest.raises(CuratorError) as err:
        await curator.show("harbour")
    assert err.value.status == 502
    assert curator.state.history == {}
    assert curator.state.current is None
    assert curator.state.last_error

    tv.fail = False
    await curator.show("harbour")
    assert curator.state.current == "harbour"
    assert curator.state.last_error is None


async def test_hidden_works_are_never_chosen(make_curator):
    tv = RecordingTv()
    curator = make_curator(tv)
    await curator.refresh_catalog()
    for work_id in ("wave", "skaters", "snowfield", "poppies", "bathers"):
        await curator.hide(work_id)
    summary = await curator.next()
    assert summary["id"] == "harbour"


async def test_a_work_queued_in_advance_is_shown_next(make_curator):
    tv = RecordingTv()
    curator = make_curator(tv)
    await curator.refresh_catalog()
    await curator.set_queued("harbour")
    summary = await curator.next()
    assert summary["id"] == "harbour"
    assert summary["reason"] == "chosen in advance"
    assert curator.state.queued is None


async def test_the_forecast_makes_matching_works_more_likely(make_curator):
    async def freezing(config):
        return {NOW.date(): frozenset({"freezing"})}

    curator = make_curator(RecordingTv(), forecast=freezing)
    await curator.refresh_catalog()
    await curator.update_settings(config={"latitude": 52.37, "longitude": 4.90})
    view = await curator.candidates_view()
    assert view["works"][0]["id"] == "skaters"
    assert view["works"][0]["chance"] == pytest.approx(55.6, abs=0.1)
    assert "poppies" not in {w["id"] for w in view["works"]}  # a summer work in winter
    assert "bathers" not in {w["id"] for w in view["works"]}  # nudity is off by default


async def test_a_failing_forecast_drops_the_weather_rule_but_keeps_the_season(make_curator):
    from curator.weather import WeatherError

    async def broken(config):
        raise WeatherError("no signal")

    curator = make_curator(RecordingTv(), forecast=broken)
    await curator.refresh_catalog()
    await curator.update_settings(config={"latitude": 52.37, "longitude": 4.90})
    view = await curator.candidates_view()
    assert {w["id"] for w in view["works"]} == {"wave", "skaters", "snowfield", "harbour"}


async def test_old_uploads_are_removed_from_the_tv(make_curator, monkeypatch):
    monkeypatch.setattr("curator.manager.TV_KEEP", 2)
    tv = RecordingTv()
    curator = make_curator(tv)
    await curator.refresh_catalog()
    for work_id in ("wave", "skaters", "harbour"):
        await curator.show(work_id)
    assert tv.deleted == ["MY_F0001"]
    assert list(curator.state.uploads) == ["skaters", "harbour"]


async def test_favourites_change_a_works_tier(make_curator):
    curator = make_curator(RecordingTv())
    await curator.refresh_catalog()
    assert curator.tier("harbour") == "a"
    await curator.set_favorite("harbour", True)
    assert curator.tier("harbour") == "s"
    assert curator.tier("wave") == "s"  # a catalogue top pick starts as a favourite
    await curator.set_favorite("wave", False)
    assert curator.tier("wave") == "a"


async def test_state_and_settings_survive_a_restart(make_curator, tmp_path):
    tv = RecordingTv()
    curator = make_curator(tv)
    await curator.refresh_catalog()
    await curator.update_settings(rules={"repeat_days": 30, "seasons": {"winter": "always"}})
    await curator.set_favorite("harbour", True)
    await curator.show("harbour")

    again = make_curator(tv)
    assert again.state.current == "harbour"
    assert again.state.favorites == ["harbour"]
    assert again.settings.repeat_days == 30
    assert again.settings.seasons["winter"].value == "always"


async def test_update_settings_rejects_unknown_and_invalid_values(make_curator):
    curator = make_curator(RecordingTv())
    with pytest.raises(ValueError):
        await curator.update_settings(rules={"no_such_setting": 1})
    with pytest.raises(ValueError):
        await curator.update_settings(rules={"palette": "chartreuse"})
    with pytest.raises(ValueError):
        await curator.update_settings(config={"change_time": "late"})
    assert curator.config.change_time == "07:00"  # nothing was applied


async def test_a_paused_rotation_skips_the_daily_change(make_curator):
    tv = RecordingTv()
    curator = make_curator(tv)
    await curator.refresh_catalog()
    await curator.set_rotation(False)
    await curator.daily_change()
    assert tv.uploads == []
    await curator.set_rotation(True)
    await curator.daily_change()
    assert len(tv.uploads) == 1


async def test_an_unknown_work_is_a_404(make_curator):
    curator = make_curator(RecordingTv())
    await curator.refresh_catalog()
    with pytest.raises(CuratorError) as err:
        await curator.show("no-such-work")
    assert err.value.status == 404


async def test_an_unreachable_catalogue_is_a_503(tmp_path):
    curator = Curator(
        data_dir=tmp_path / "data",
        tv=RecordingTv(),
        forecast=lambda config: None,
        now=lambda: NOW,
        make_source=lambda url: CatalogSource(str(tmp_path / "missing")),
    )
    with pytest.raises(CuratorError) as err:
        await curator.refresh_catalog()
    assert err.value.status == 503


async def test_the_status_describes_what_is_on_screen(make_curator):
    curator = make_curator(RecordingTv())
    await curator.refresh_catalog()
    assert curator.status()["current"] is None
    await curator.show("harbour")
    status = curator.status()
    assert status["current"]["id"] == "harbour"
    assert status["current"]["title"] == "Harbour"
    assert status["reason"] == "chosen by hand"
    assert status["shown_on"] == dt.date(2027, 1, 15).isoformat()
    assert status["catalogue_size"] == 6
