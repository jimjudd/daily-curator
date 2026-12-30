# ABOUTME: Tests for the Curator: choosing, showing, hiding, favourites, settings and status.
# ABOUTME: They run against a real catalogue folder, real JSON files and a recording TV.
import asyncio
import datetime as dt

import pytest
from curator_helpers import NOW, RecordingTv

from curator.catalog import CatalogSource
from curator.manager import Curator, CuratorError
from curator.store import Store
from curator.weather import WeatherError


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
    assert again.state.uploads == curator.state.uploads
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


async def test_no_allowed_work_is_a_409(make_curator):
    tv = RecordingTv()
    curator = make_curator(tv)
    await curator.refresh_catalog()
    for work_id in ("wave", "skaters", "snowfield", "harbour", "poppies", "bathers"):
        await curator.hide(work_id)
    with pytest.raises(CuratorError) as err:
        await curator.next()
    assert err.value.status == 409
    assert curator.state.current is None
    assert tv.uploads == []


async def test_unhide_allows_a_work_again(make_curator):
    curator = make_curator(RecordingTv())
    await curator.refresh_catalog()
    await curator.hide("harbour")
    await curator.hide("wave")
    await curator.unhide("harbour")
    assert curator.state.hidden == ["wave"]
    await curator.unhide()
    assert curator.state.hidden == []
    view = await curator.candidates_view()
    assert "harbour" in {w["id"] for w in view["works"]}


async def test_a_bad_rule_discards_a_good_config_change(make_curator):
    curator = make_curator(RecordingTv())
    old_style = curator.config.matte_style
    with pytest.raises(ValueError):
        await curator.update_settings(
            config={"matte_style": "modern", "matte_color": "polar"}, rules={"palette": "chartreuse"}
        )
    assert curator.config.matte_style == old_style
    assert make_curator(RecordingTv()).config.matte_style == old_style


async def test_only_our_own_uploads_are_deleted(make_curator, monkeypatch):
    monkeypatch.setattr("curator.manager.TV_KEEP", 1)
    tv = RecordingTv()
    curator = make_curator(tv)
    await curator.refresh_catalog()
    for work_id in ("wave", "skaters", "harbour"):
        await curator.show(work_id)
    assert tv.deleted
    uploaded = [content_id for content_id, _, _ in tv.uploads]
    assert all(content_id in uploaded for content_id in tv.deleted)


async def test_a_disk_error_while_showing_is_reported_and_recorded(make_curator, monkeypatch):
    curator = make_curator(RecordingTv())
    await curator.refresh_catalog()

    async def broken(artwork, target):
        raise OSError("disk full")

    monkeypatch.setattr(curator._source, "fetch_image", broken)
    with pytest.raises(CuratorError):
        await curator.show("harbour")
    assert curator.state.last_error
    assert curator.state.history == {}


async def test_a_cleanup_failure_does_not_fail_the_change(make_curator, monkeypatch, tmp_path):
    def broken(folder, keep, current):
        raise OSError("cannot prune")

    monkeypatch.setattr("curator.manager._prune_cache", broken)
    curator = make_curator(RecordingTv())
    await curator.refresh_catalog()
    await curator.show("harbour")
    assert curator.state.current == "harbour"
    assert curator.state.last_error is None
    assert make_curator(RecordingTv()).state.current == "harbour"


async def test_simultaneous_changes_are_serialised(make_curator):
    tv = RecordingTv()
    curator = make_curator(tv)
    await curator.refresh_catalog()
    first, second = await asyncio.gather(curator.next(), curator.next())
    assert len(tv.selected) == 2
    assert curator.state.current in {first["id"], second["id"]}
    assert set(curator.state.history) == {first["id"], second["id"]}
    assert set(curator.state.uploads) == set(curator.state.history)


@pytest.mark.parametrize("work_id", ["wave", "skaters", "snowfield", "harbour"])
async def test_hiding_a_work_while_a_change_is_chosen_never_leaves_it_on_screen(make_curator, work_id):
    curator = make_curator(RecordingTv())
    await curator.refresh_catalog()
    await asyncio.gather(curator.next(), curator.hide(work_id))
    assert curator.state.current not in curator.state.hidden


async def test_a_queued_work_that_is_hidden_is_ignored(make_curator):
    curator = make_curator(RecordingTv())
    await curator.refresh_catalog()
    await curator.set_queued("harbour")
    await curator.hide("harbour")
    summary = await curator.next()
    assert summary["id"] != "harbour"
    assert curator.state.queued is None


async def test_hiding_a_favourite_removes_it_from_favourites(make_curator):
    curator = make_curator(RecordingTv())
    await curator.refresh_catalog()
    await curator.set_favorite("harbour", True)
    await curator.hide("harbour")
    assert "harbour" not in curator.state.favorites
    assert curator.tier("harbour") == "a"


async def test_cache_pruning_keeps_the_work_on_screen(make_curator, monkeypatch, tmp_path):
    monkeypatch.setattr("curator.manager.CACHE_KEEP", 1)
    curator = make_curator(RecordingTv())
    await curator.refresh_catalog()
    await curator.show("wave")
    await curator.show("harbour")
    assert (tmp_path / "data" / "catalog" / "images" / "harbour.jpg").exists()


async def test_a_hidden_work_is_refused_when_chosen_by_the_rules(make_curator):
    tv = RecordingTv()
    curator = make_curator(tv)
    await curator.refresh_catalog()
    await curator.hide("harbour")
    with pytest.raises(CuratorError) as err:
        await curator.show("harbour", manual=False, reason="x")
    assert err.value.status == 409
    assert tv.uploads == []
    assert tv.selected == []


async def test_a_fresh_upload_is_saved_before_it_is_selected(make_curator, tmp_path):
    class SelectFails(RecordingTv):
        async def select(self, content_id):
            raise RuntimeError("the process was interrupted")  # nothing in the curator handles this

    curator = make_curator(SelectFails())
    await curator.refresh_catalog()
    with pytest.raises(RuntimeError):
        await curator.show("harbour")
    assert Store(tmp_path / "data").load_state().uploads == {"harbour": "MY_F0001"}


async def test_settings_are_saved_before_they_are_applied(make_curator, monkeypatch):
    curator = make_curator(RecordingTv())
    old_style = curator.config.matte_style

    def broken(config, settings):
        raise OSError("disk full")

    monkeypatch.setattr(curator.store, "save_settings", broken)
    with pytest.raises(OSError):
        await curator.update_settings(config={"matte_style": "modern"})
    assert curator.config.matte_style == old_style


async def test_a_daily_change_that_finds_no_allowed_work_records_the_error(make_curator):
    curator = make_curator(RecordingTv())
    await curator.refresh_catalog()
    for work_id in ("wave", "skaters", "snowfield", "harbour", "poppies", "bathers"):
        await curator.hide(work_id)
    with pytest.raises(CuratorError) as err:
        await curator.daily_change()
    assert err.value.status == 409
    assert curator.status()["last_error"] == "No artwork is allowed by the current settings"
    assert Store(curator.store.state_file.parent).load_state().last_error == curator.status()["last_error"]


async def test_a_daily_change_with_no_catalogue_records_the_error(tmp_path):
    from curator_helpers import no_forecast

    curator = Curator(
        data_dir=tmp_path / "data",
        tv=RecordingTv(),
        forecast=no_forecast,
        now=lambda: NOW,
        make_source=lambda url: CatalogSource(str(tmp_path / "missing")),
    )
    with pytest.raises(CuratorError) as err:
        await curator.daily_change()
    assert err.value.status == 503
    assert "catalogue" in curator.status()["last_error"]


async def test_a_successful_daily_change_clears_the_error(make_curator):
    curator = make_curator(RecordingTv())
    await curator.refresh_catalog()
    curator.state.last_error = "earlier trouble"
    await curator.daily_change()
    assert curator.status()["last_error"] is None


async def test_an_unreachable_tv_keeps_the_record_of_an_upload_it_already_has(make_curator):
    tv = RecordingTv()
    curator = make_curator(tv)
    await curator.refresh_catalog()
    await curator.show("harbour")
    uploads, mattes = dict(curator.state.uploads), dict(curator.state.mattes)
    tv.fail = True
    with pytest.raises(CuratorError):
        await curator.show("harbour")
    assert curator.state.uploads == uploads == {"harbour": "MY_F0001"}
    assert curator.state.mattes == mattes
    assert tv.deleted == []


async def test_an_upload_the_tv_no_longer_selects_is_replaced_and_the_old_copy_deleted(make_curator):
    tv = RecordingTv()
    curator = make_curator(tv)
    await curator.refresh_catalog()
    await curator.show("harbour")
    tv.fail_select_once = True
    await curator.show("harbour")
    assert curator.state.uploads == {"harbour": "MY_F0002"}
    assert tv.deleted == ["MY_F0001"]
    assert tv.selected[-1] == "MY_F0002"


async def test_a_failed_delete_of_the_old_copy_does_not_fail_the_change(make_curator):
    tv = RecordingTv()
    curator = make_curator(tv)
    await curator.refresh_catalog()
    await curator.show("harbour")
    tv.fail_select_once = True
    tv.fail_delete = True
    await curator.show("harbour")
    assert curator.state.uploads == {"harbour": "MY_F0002"}
    assert curator.state.last_error is None


async def test_a_change_records_when_it_was_shown(make_curator):
    curator = make_curator(RecordingTv())
    await curator.refresh_catalog()
    before = NOW - dt.timedelta(minutes=1)
    assert curator.state.shown_at is None
    assert curator.changed_since(before) is False
    await curator.show("harbour")
    assert curator.state.shown_at == NOW.isoformat()
    assert curator.changed_since(before) is True
    assert curator.changed_since(NOW) is False
    assert curator.changed_since(NOW + dt.timedelta(minutes=1)) is False


async def test_a_change_is_not_due_before_the_change_time(make_curator):
    curator = make_curator(RecordingTv())
    await curator.update_settings(config={"change_time": "08:00"})
    assert curator.catch_up_due() is False


async def test_a_change_is_due_after_the_change_time_when_nothing_was_shown_today(make_curator):
    curator = make_curator(RecordingTv())
    assert curator.catch_up_due() is True
    curator.state.shown_at = (NOW - dt.timedelta(days=1)).isoformat()
    assert curator.catch_up_due() is True


async def test_a_change_is_not_due_when_one_was_shown_today(make_curator):
    curator = make_curator(RecordingTv())
    await curator.refresh_catalog()
    await curator.show("harbour")
    assert curator.catch_up_due() is False


async def test_a_change_is_not_due_while_the_rotation_is_paused(make_curator):
    curator = make_curator(RecordingTv())
    await curator.set_rotation(False)
    assert curator.catch_up_due() is False


async def test_a_failed_delete_keeps_the_record_so_the_next_tidy_retries(make_curator, monkeypatch):
    monkeypatch.setattr("curator.manager.TV_KEEP", 2)
    tv = RecordingTv()
    curator = make_curator(tv)
    await curator.refresh_catalog()
    await curator.show("wave")
    await curator.show("skaters")
    tv.fail_delete = True
    await curator.show("harbour")
    assert list(curator.state.uploads) == ["wave", "skaters", "harbour"]
    assert tv.deleted == []
    tv.fail_delete = False
    await curator.show("poppies")
    assert tv.deleted == ["MY_F0001", "MY_F0002"]
    assert list(curator.state.uploads) == ["harbour", "poppies"]


async def test_a_slow_forecast_does_not_block_other_requests(make_curator):
    started, release = asyncio.Event(), asyncio.Event()

    async def slow_forecast(config):
        started.set()
        await release.wait()
        return {}

    curator = make_curator(RecordingTv(), forecast=slow_forecast)
    await curator.refresh_catalog()
    await curator.update_settings(config={"latitude": 52.37, "longitude": 4.90})
    task = asyncio.create_task(curator.next())
    try:
        await asyncio.wait_for(started.wait(), 1)
        await asyncio.wait_for(curator.hide("bathers"), 1)
    finally:
        release.set()
        await task
    assert "bathers" in curator.state.hidden


async def test_hiding_the_work_on_screen_succeeds_when_the_next_one_cannot_be_shown(make_curator):
    tv = RecordingTv()
    curator = make_curator(tv)
    await curator.refresh_catalog()
    await curator.show("harbour")
    tv.fail = True
    await curator.hide("harbour")
    assert "harbour" in curator.state.hidden
    assert curator.state.last_error


async def test_hiding_the_work_on_screen_records_that_no_other_work_is_allowed(make_curator):
    curator = make_curator(RecordingTv())
    await curator.refresh_catalog()
    await curator.show("harbour")
    for work_id in curator.works:
        if work_id != "harbour":
            await curator.hide(work_id)
    assert curator.state.last_error is None
    await curator.hide("harbour")
    assert curator.state.last_error == "No artwork is allowed by the current settings"


async def test_the_status_tells_whether_the_weather_rules_can_work(make_curator):
    curator = make_curator(RecordingTv())
    status = curator.status()
    assert status["location_set"] is False
    assert status["weather_active"] is False
    await curator.update_settings(config={"latitude": 52.37, "longitude": 4.90})
    status = curator.status()
    assert status["location_set"] is True
    assert status["weather_active"] is True
    await curator.update_settings(rules={"weather_mode": False})
    status = curator.status()
    assert status["location_set"] is True
    assert status["weather_active"] is False
