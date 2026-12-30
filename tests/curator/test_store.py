# ABOUTME: Tests for the curator's config, state and settings persistence.
# ABOUTME: They cover defaults, environment overrides, validation and JSON round trips.
import pytest

from curator.selection import Palette, Preference, Settings
from curator.store import DEFAULT_CATALOG_URL, DEFAULT_CHANGE_TIME, Config, State, Store, settings_from_dict


def test_a_new_install_gets_its_countrys_occasions(tmp_path, monkeypatch):
    monkeypatch.setenv("CURATOR_COUNTRY", "nl")
    config, settings = Store(tmp_path).load_settings()
    assert config.country == "NL"
    assert settings.occasions["kings_day"] is True
    assert settings.occasions["independence_day"] is False


def test_environment_variables_give_the_defaults(tmp_path, monkeypatch):
    monkeypatch.setenv("CURATOR_LATITUDE", "52.37")
    monkeypatch.setenv("CURATOR_LONGITUDE", "4.90")
    monkeypatch.setenv("CURATOR_CHANGE_TIME", "06:30")
    config, _ = Store(tmp_path).load_settings()
    assert (config.latitude, config.longitude, config.change_time) == (52.37, 4.90, "06:30")


def test_settings_round_trip(tmp_path):
    store = Store(tmp_path)
    config, settings = store.load_settings()
    settings.palette = Palette.WARM
    settings.seasons["winter"] = Preference.ALWAYS
    settings.repeat_days = 30
    settings.subjects["people"] = False
    config.change_time = "06:30"
    config.matte_style = "modern"
    store.save_settings(config, settings)

    config2, settings2 = Store(tmp_path).load_settings()
    assert settings2.palette is Palette.WARM
    assert settings2.seasons["winter"] is Preference.ALWAYS
    assert settings2.seasons["spring"] is Preference.AUTO
    assert settings2.repeat_days == 30
    assert settings2.subjects["people"] is False
    assert config2.change_time == "06:30"
    assert config2.matte_style == "modern"


def test_settings_that_are_only_for_one_choice_are_not_stored(tmp_path):
    store = Store(tmp_path)
    config, settings = store.load_settings()
    settings.palette_only = True
    settings.only_subjects = frozenset({"nature"})
    store.save_settings(config, settings)
    _, loaded = Store(tmp_path).load_settings()
    assert loaded.palette_only is False
    assert loaded.only_subjects is None


def test_a_corrupt_settings_file_is_backed_up_and_replaced_by_defaults(tmp_path):
    (tmp_path / "curator_settings.json").write_text("{not json")
    _, settings = Store(tmp_path).load_settings()
    assert settings == Settings(occasions=Settings.occasion_defaults(None))
    assert list(tmp_path.glob("curator_settings.corrupt.*"))


def test_a_settings_file_with_a_bad_value_falls_back_to_defaults(tmp_path):
    (tmp_path / "curator_settings.json").write_text('{"config": {}, "rules": {"palette": "chartreuse"}}')
    _, settings = Store(tmp_path).load_settings()
    assert settings.palette is Palette.ANY


def test_saving_leaves_no_temporary_file(tmp_path):
    data_dir = tmp_path / "data"  # Docent's autouse fixture puts a .cache folder in tmp_path itself
    store = Store(data_dir)
    store.save_state(State(current="harbour"))
    assert sorted(p.name for p in data_dir.iterdir()) == ["curator_state.json"]


def test_state_round_trip_ignores_unknown_keys(tmp_path):
    store = Store(tmp_path)
    store.save_state(State(current="harbour", history={"harbour": "2027-01-15"}, favorites=["wave"]))
    path = tmp_path / "curator_state.json"
    path.write_text(path.read_text().replace('"current"', '"from_the_future": 1, "current"'))
    state = Store(tmp_path).load_state()
    assert state.current == "harbour"
    assert state.history == {"harbour": "2027-01-15"}
    assert state.favorites == ["wave"]


@pytest.mark.parametrize(
    "changes",
    [
        {"change_time": "7 o'clock"},
        {"latitude": 95.0, "longitude": 0.0},
        {"latitude": 10.0},
        {"matte_style": "bogus"},
        {"matte_color": "bogus"},
    ],
)
def test_config_rejects_invalid_values(changes):
    with pytest.raises(ValueError):
        Config.from_dict(changes, base=Config()).validate()


def test_config_rejects_unknown_keys():
    with pytest.raises(ValueError, match="unknown"):
        Config.from_dict({"colour_of_the_sky": "blue"}, base=Config())


@pytest.mark.parametrize("value", ["07:00+01:00", "07", "7am", "24:00", "07:60", "7:00", "07:00:00"])
def test_change_time_must_be_hours_and_minutes(value):
    with pytest.raises(ValueError):
        Config.from_dict({"change_time": value}, base=Config()).validate()


def test_an_invalid_change_time_in_the_environment_falls_back_to_the_default(tmp_path, monkeypatch):
    monkeypatch.setenv("CURATOR_CHANGE_TIME", "07:00+01:00")
    monkeypatch.setenv("CURATOR_COUNTRY", "nl")
    config, _ = Store(tmp_path).load_settings()
    assert config.change_time == DEFAULT_CHANGE_TIME
    assert config.country == "NL"  # the other values stay


@pytest.mark.parametrize(
    "rules",
    [
        {"repeat_days": "abc"},
        {"repeat_days": True},
        {"repeat_days": 0},
        {"season_mode": "yes"},
        {"allow_nudity": 1},
        {"seasons": ["winter"]},
        {"subjects": "nature"},
    ],
)
def test_settings_reject_values_of_the_wrong_type(rules):
    with pytest.raises(ValueError):
        settings_from_dict(rules)


@pytest.mark.parametrize("config", [{"latitude": [1], "longitude": 0}, {"latitude": "north", "longitude": 0}, {"change_time": 7}, {"matte_style": 3}])
def test_config_values_of_the_wrong_type_are_value_errors(config):
    with pytest.raises(ValueError):
        Config.from_dict(config, base=Config()).validate()


@pytest.mark.parametrize("config", [{"latitude": [1], "longitude": 0}, {"change_time": 7}])
async def test_nothing_is_persisted_when_a_setting_has_the_wrong_type(make_curator, tmp_path, config):
    from curator_helpers import RecordingTv

    curator = make_curator(RecordingTv())
    with pytest.raises(ValueError):
        await curator.update_settings(config=config)
    with pytest.raises(ValueError):
        await curator.update_settings(rules={"repeat_days": "abc"})
    assert not (tmp_path / "data" / "curator_settings.json").exists()


def test_config_rejects_a_different_catalog_url_but_allows_an_unchanged_one():
    base = Config(catalog_url="https://catalog.example/a")
    with pytest.raises(ValueError, match="CURATOR_CATALOG_URL"):
        Config.from_dict({"catalog_url": "https://catalog.example/b"}, base=base)
    assert Config.from_dict({"catalog_url": base.catalog_url}, base=base).catalog_url == base.catalog_url


def test_the_environment_catalog_url_wins_over_a_saved_one(tmp_path, monkeypatch):
    store = Store(tmp_path)
    store.save_settings(Config(catalog_url="https://catalog.example/saved", change_time="06:15"), Settings())
    monkeypatch.setenv("CURATOR_CATALOG_URL", "https://catalog.example/env")
    config, _ = store.load_settings()
    assert config.catalog_url == "https://catalog.example/env"
    assert config.change_time == "06:15"  # the rest of the saved config still applies


def test_a_stale_saved_catalog_url_is_replaced_by_the_default(tmp_path):
    store = Store(tmp_path)
    store.save_settings(Config(catalog_url="https://catalog.example/stale"), Settings())
    config, _ = store.load_settings()
    assert config.catalog_url == DEFAULT_CATALOG_URL
