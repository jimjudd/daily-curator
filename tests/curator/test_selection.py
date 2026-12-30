# ABOUTME: Tests for the ported Frame of Mind selection rules.
# ABOUTME: They cover candidate pools, weights, seasons, weather, repeats and settings.
import datetime as dt
import random

import pytest

from curator.selection import (
    Palette,
    Preference,
    Selection,
    Settings,
    Work,
    candidates,
    choose,
    easter_sunday,
    everyday_count,
    occasions_on,
    palette_matches,
    season_for,
    too_few_works,
)

TODAY = dt.date(2027, 1, 15)


def works():
    return [
        Work("skaters", frozenset({"winter"}), frozenset({"freezing"})),
        Work("snowfield", frozenset({"winter"}), frozenset({"snow"})),
        Work("harbour", frozenset(), frozenset()),
        Work("poppies", frozenset({"summer"}), frozenset({"sunny", "hot"})),
        Work("storm", frozenset({"summer"}), frozenset({"storm"})),
        Work("blossom", frozenset({"spring"}), frozenset()),
    ]


def run(settings=None, n=400, **kwargs):
    rng = random.Random(1)
    counts = {}
    for _ in range(n):
        c = choose(works(), settings or Settings(), today=TODAY, rng=rng, **kwargs)
        counts[c.id] = counts.get(c.id, 0) + 1
    return counts


@pytest.mark.parametrize(
    ("day", "southern", "season"),
    [
        (dt.date(2027, 1, 1), False, "winter"),
        (dt.date(2027, 3, 1), False, "spring"),
        (dt.date(2027, 8, 31), False, "summer"),
        (dt.date(2027, 11, 30), False, "autumn"),
        (dt.date(2027, 12, 1), False, "winter"),
        (dt.date(2027, 1, 1), True, "summer"),
        (dt.date(2027, 7, 1), True, "winter"),
    ],
)
def test_season_for(day, southern, season):
    assert season_for(day, southern) == season


def test_season_sets_the_pool():
    assert set(run(season="winter")) == {"skaters", "snowfield", "harbour"}


def test_season_mode_off_uses_everything():
    assert set(run(Settings(season_mode=False), season="winter")) == {w.id for w in works()}


def test_always_season_joins_the_pool():
    s = Settings()
    s.seasons["spring"] = Preference.ALWAYS
    assert "blossom" in run(s, season="winter")


def test_never_wins_over_always_and_season():
    s = Settings()
    s.seasons["winter"] = Preference.NEVER
    assert set(run(s, season="winter")) == {"harbour"}


def test_never_weather_excludes():
    s = Settings()
    s.weather["freezing"] = Preference.NEVER
    assert "skaters" not in run(s, season="winter", forecast=frozenset({"freezing"}))


def test_weather_boosts_matching_works():
    counts = run(season="winter", forecast=frozenset({"freezing"}))
    assert counts["skaters"] > 2 * counts["harbour"]


def test_weather_mode_off_ignores_forecast():
    counts = run(Settings(weather_mode=False), season="winter", forecast=frozenset({"freezing"}))
    assert counts["skaters"] < 2 * counts["harbour"]


def test_contradicting_works_left_out():
    assert set(run(Settings(season_mode=False), season="summer", forecast=frozenset({"hot"}))) == {
        "harbour",
        "poppies",
        "storm",
        "blossom",
    }


def test_weather_never_empties_the_pool():
    only_snow = [Work("snowfield", frozenset(), frozenset({"snow"}))]
    c = choose(only_snow, Settings(), today=TODAY, season="summer", forecast=frozenset({"hot"}))
    assert c.id == "snowfield"


def test_always_weather_counts_as_forecast():
    s = Settings()
    s.weather["freezing"] = Preference.ALWAYS
    counts = run(s, season="winter")
    assert counts["skaters"] > 2 * counts["harbour"]


def test_recent_works_are_skipped():
    history = {"skaters": TODAY - dt.timedelta(days=3), "snowfield": TODAY - dt.timedelta(days=100)}
    assert set(run(season="winter", history=history)) == {"snowfield", "harbour"}


def test_falls_back_to_least_recently_shown():
    history = {
        "skaters": TODAY - dt.timedelta(days=1),
        "snowfield": TODAY - dt.timedelta(days=5),
        "harbour": TODAY - dt.timedelta(days=2),
    }
    assert set(run(season="winter", history=history)) == {"snowfield"}


def test_excluded_ids():
    assert "harbour" not in run(season="winter", exclude={"harbour"})


def test_content_rules():
    ws = [Work("a", nudity=True), Work("b")]
    assert choose(ws, Settings(), today=TODAY, season="winter").id == "b"
    assert choose([Work("a", violence=True)], Settings(), today=TODAY, season="winter") is None


def test_nothing_allowed_returns_none():
    assert choose([], Settings(), today=TODAY, season="winter") is None


def topical_works():
    return [Work("rainy-street", weather=frozenset({"rain"}), topical=True), Work("harbour")]


def test_topical_work_needs_its_weather():
    rng = random.Random(1)
    chosen = {
        choose(topical_works(), Settings(), today=TODAY, season="winter", forecast=frozenset({"sunny"}), rng=rng).id
        for _ in range(100)
    }
    assert chosen == {"harbour"}


def test_topical_work_shown_when_forecast():
    rng = random.Random(1)
    chosen = {
        choose(topical_works(), Settings(), today=TODAY, season="winter", forecast=frozenset({"rain"}), rng=rng).id
        for _ in range(100)
    }
    assert "rainy-street" in chosen


def test_topical_work_with_always():
    s = Settings()
    s.weather["rain"] = Preference.ALWAYS
    rng = random.Random(1)
    chosen = {choose(topical_works(), s, today=TODAY, season="winter", rng=rng).id for _ in range(100)}
    assert "rainy-street" in chosen


def test_topical_work_ignored_when_weather_mode_off():
    rng = random.Random(1)
    chosen = {
        choose(topical_works(), Settings(weather_mode=False), today=TODAY, season="winter", rng=rng).id
        for _ in range(100)
    }
    assert chosen == {"rainy-street", "harbour"}


def test_topical_never_empties_the_pool():
    only = [Work("rainy-street", weather=frozenset({"rain"}), topical=True)]
    assert choose(only, Settings(), today=TODAY, season="winter").id == "rainy-street"


def test_candidates_match_choose():
    works = [Work("a", weather=frozenset({"sunny"})), Work("b"), Work("c", weather=frozenset({"snow"}))]
    pool = candidates(works, Settings(), today=TODAY, season="summer", forecast=frozenset({"sunny", "hot"}))
    assert [w.id for w in pool.works] == ["a", "b"]  # snow contradicts a hot day
    chances = pool.chances()
    assert chances["a"] > chances["b"]
    assert abs(sum(chances.values()) - 1) < 1e-9
    rng = random.Random(3)
    chosen = {
        choose(works, Settings(), today=TODAY, season="summer", forecast=frozenset({"sunny", "hot"}), rng=rng).id
        for _ in range(200)
    }
    assert chosen == {"a", "b"}


@pytest.mark.parametrize(
    ("day", "expected"),
    [
        (dt.date(2026, 12, 24), {"christmas"}),
        (dt.date(2026, 12, 26), {"christmas"}),
        (dt.date(2026, 12, 27), set()),
        (dt.date(2026, 12, 31), {"new_years_eve"}),
        (dt.date(2027, 4, 27), {"kings_day"}),
        (dt.date(2025, 4, 26), {"kings_day"}),  # the 27th was a Sunday
        (dt.date(2025, 4, 27), set()),
        (dt.date(2027, 7, 4), {"independence_day"}),
        (dt.date(2027, 7, 14), {"bastille_day"}),
        (dt.date(2027, 11, 11), {"armistice_day"}),
        (dt.date(2027, 5, 8), {"ww2_remembrance"}),
        (dt.date(2027, 5, 4), set()),
    ],
)
def test_occasions_on(day, expected):
    assert occasions_on(day) == expected


def test_ww2_remembrance_in_the_netherlands():
    assert occasions_on(dt.date(2027, 5, 4), "NL") == {"ww2_remembrance"}
    assert occasions_on(dt.date(2027, 5, 5), "NL") == {"ww2_remembrance"}
    assert occasions_on(dt.date(2027, 5, 8), "NL") == set()


def festive_works():
    return [
        Work("nativity", frozenset({"winter"}), occasions=frozenset({"christmas"})),
        Work("liberty", occasions=frozenset({"bastille_day"}), nudity=True, violence=True),
        Work("harbour"),
        Work("skaters", frozenset({"winter"})),
    ]


def ids(pool):
    return {w.id for w in pool.works}


def test_occasion_works_take_over_on_their_day():
    s = Settings(occasions={"christmas": True})
    pool = candidates(festive_works(), s, today=dt.date(2026, 12, 25), season="winter")
    assert ids(pool) == {"nativity"}
    assert pool.reasons == ["christmas"]


def test_season_narrows_occasion_works():
    works = [
        Work("snowy-xmas", frozenset({"winter"}), occasions=frozenset({"christmas"})),
        Work("nativity", occasions=frozenset({"christmas"})),
        Work("harbour"),
    ]
    s = Settings(occasions={"christmas": True})
    day = dt.date(2026, 12, 25)
    assert ids(candidates(works, s, today=day, season="winter")) == {"snowy-xmas", "nativity"}
    assert ids(candidates(works, s, today=day, season="summer")) == {"nativity"}  # southern hemisphere
    no_seasons = Settings(occasions={"christmas": True}, season_mode=False)
    assert ids(candidates(works, no_seasons, today=day, season="summer")) == {"snowy-xmas", "nativity"}


def test_occasion_works_out_of_season_when_none_fit():
    works = [Work("snowy-xmas", frozenset({"winter"}), occasions=frozenset({"christmas"})), Work("harbour")]
    s = Settings(occasions={"christmas": True})
    assert ids(candidates(works, s, today=dt.date(2026, 12, 25), season="summer")) == {"snowy-xmas"}


def test_occasion_works_stay_out_on_other_days():
    s = Settings(occasions={"christmas": True})
    assert ids(candidates(festive_works(), s, today=dt.date(2026, 12, 28), season="winter")) == {"harbour", "skaters"}


def test_occasion_off():
    s = Settings(occasions={"christmas": False})
    assert ids(candidates(festive_works(), s, today=dt.date(2026, 12, 25), season="winter")) == {"harbour", "skaters"}


def test_occasion_content_switches():
    day = dt.date(2027, 7, 14)
    on = {"bastille_day": True}
    assert "liberty" not in ids(candidates(festive_works(), Settings(occasions=on), today=day, season="summer"))
    only_nudity = Settings(occasions=on, occasion_nudity=True)
    assert "liberty" not in ids(candidates(festive_works(), only_nudity, today=day, season="summer"))
    both = Settings(occasions=on, occasion_nudity=True, occasion_violence=True)
    assert ids(candidates(festive_works(), both, today=day, season="summer")) == {"liberty"}
    general = Settings(occasions=on, allow_nudity=True, occasion_violence=True)
    assert ids(candidates(festive_works(), general, today=day, season="summer")) == {"liberty"}
    # The occasion switches do not apply on other days.
    assert "liberty" not in ids(candidates(festive_works(), both, today=dt.date(2027, 7, 15), season="summer"))


def test_occasion_works_do_not_repeat_within_the_occasion():
    works = [Work(f"xmas-{i}", occasions=frozenset({"christmas"})) for i in range(3)] + [Work("harbour")]
    s = Settings(occasions={"christmas": True})
    history = {"xmas-0": dt.date(2026, 12, 24), "xmas-1": dt.date(2025, 12, 25)}
    assert ids(candidates(works, s, today=dt.date(2026, 12, 25), season="winter", history=history)) == {
        "xmas-1",
        "xmas-2",
    }  # last year is fine


def test_occasion_defaults_by_country():
    nl = Settings.occasion_defaults("NL")
    assert nl == {
        "christmas": True,
        "new_years_eve": True,
        "easter": False,
        "kings_day": True,
        "independence_day": False,
        "bastille_day": False,
        "armistice_day": False,
        "ww2_remembrance": True,
    }
    assert Settings.occasion_defaults(None)["kings_day"] is False
    assert Settings.occasion_defaults("US")["independence_day"] is True


@pytest.mark.parametrize(
    ("year", "expected"),
    [
        (2024, dt.date(2024, 3, 31)),
        (2025, dt.date(2025, 4, 20)),
        (2027, dt.date(2027, 3, 28)),
        (2038, dt.date(2038, 4, 25)),
    ],
)
def test_easter_sunday(year, expected):
    assert easter_sunday(year) == expected


def test_easter_runs_from_good_friday_to_easter_monday():
    days = [dt.date(2027, 3, 25) + dt.timedelta(days=n) for n in range(6)]  # Thursday to Tuesday
    assert ["easter" in occasions_on(d) for d in days] == [False, True, True, True, True, False]


def tiered_works():
    return [Work("s1", tier="s"), Work("a1", tier="a"), Work("b1", tier="b"), Work("c1", tier="c")]


def test_selection_limits_the_tiers():
    def pool(sel):
        return ids(candidates(tiered_works(), Settings(selection=sel), today=TODAY, season="winter"))

    assert pool(Selection.CURATED) == {"s1", "a1"}
    assert pool(Selection.BROAD) == {"s1", "a1", "b1"}
    assert pool(Selection.EVERYTHING) == {"s1", "a1", "b1", "c1"}


def test_lower_tiers_are_chosen_less_often():
    chances = candidates(
        tiered_works(), Settings(selection=Selection.EVERYTHING), today=TODAY, season="winter"
    ).chances()
    assert chances["s1"] == pytest.approx(2 * chances["a1"])
    assert chances["a1"] == pytest.approx(2 * chances["b1"]) == pytest.approx(4 * chances["c1"])


def test_any_subject_switched_off_hides_the_work():
    works = [
        Work("harbour", subjects=frozenset({"cityscape", "people"})),
        Work("meadow", subjects=frozenset({"nature"})),
        Work("portrait", subjects=frozenset({"people"})),
    ]
    s = Settings()
    s.subjects["cityscape"] = False
    assert ids(candidates(works, s, today=TODAY, season="winter")) == {"meadow", "portrait"}
    s.subjects["people"] = False
    assert ids(candidates(works, s, today=TODAY, season="winter")) == {"meadow"}


def test_religious_works_are_off_by_default_and_mythology_on():
    works = [Work("altarpiece", religious=True), Work("orpheus", mythology=True), Work("meadow")]
    assert ids(candidates(works, Settings(), today=TODAY, season="winter")) == {"orpheus", "meadow"}
    s = Settings(allow_religious=True, allow_mythology=False)
    assert ids(candidates(works, s, today=TODAY, season="winter")) == {"altarpiece", "meadow"}


def test_religious_works_on_occasions():
    works = [
        Work("nativity", occasions=frozenset({"christmas"}), religious=True),
        Work("tree", occasions=frozenset({"christmas"})),
    ]
    day = dt.date(2026, 12, 25)
    s = Settings(occasions={"christmas": True})
    assert ids(candidates(works, s, today=day, season="winter")) == {"nativity", "tree"}  # on by default
    s.occasion_religious = False
    assert ids(candidates(works, s, today=day, season="winter")) == {"tree"}
    s.occasion_religious = True
    # Not on other days.
    assert "nativity" not in ids(candidates(works, s, today=dt.date(2026, 12, 28), season="winter"))


def test_topical_work_without_a_forecast_does_not_break_the_choice():
    works = [Work("rainy-street", weather=frozenset({"rain"}), topical=True), Work("harbour"), Work("field")]
    pool = candidates(works, Settings(), today=TODAY, season="winter")
    assert ids(pool) == {"harbour", "field"}
    assert len(pool.weights) == len(pool.works)
    assert choose(works, Settings(), today=TODAY, season="winter") is not None


def test_everyday_count_follows_the_filters():
    works = [Work(f"meadow-{i}", subjects=frozenset({"nature"})) for i in range(30)]
    works += [Work("nativity", occasions=frozenset({"christmas"})), Work("altarpiece", religious=True)]
    works += [Work(f"b-{i}", tier="b") for i in range(5)]
    s = Settings()
    assert everyday_count(works, s) == 35  # occasion and religious works don't count
    assert everyday_count(works, s, exclude=["meadow-0"]) == 34
    s.subjects["nature"] = False
    assert everyday_count(works, s) == 5
    assert too_few_works(5, s)


def test_too_few_works_uses_the_repeat_window():
    assert too_few_works(50, Settings(repeat_days=60))
    assert not too_few_works(61, Settings(repeat_days=60))
    assert too_few_works(15, Settings(repeat_days=7))  # never below the minimum
    assert not too_few_works(25, Settings(repeat_days=7))


def coloured_works():
    return [Work(f"w{i}", warmth=-1 + i / 10, key=i / 20, shadows=i / 20) for i in range(20)]


def test_palette_matches_the_right_quarter():
    works = coloured_works()
    assert palette_matches(works, Palette.ANY) == frozenset()
    assert palette_matches(works, Palette.WARM) == {f"w{i}" for i in range(15, 20)}
    assert palette_matches(works, Palette.COOL) == {f"w{i}" for i in range(5)}
    assert palette_matches(works, Palette.LIGHT) == {f"w{i}" for i in range(15, 20)}
    assert palette_matches(works + [Work("no-colours")], Palette.DARK) == {f"w{i}" for i in range(3)}  # 15%


def test_palette_only_changes_the_odds():
    works = coloured_works()
    plain = candidates(works, Settings(), today=TODAY, season="winter")
    warm = candidates(works, Settings(palette=Palette.WARM), today=TODAY, season="winter")
    assert ids(plain) == ids(warm)  # nothing is left out
    chances = warm.chances()
    assert chances["w19"] == pytest.approx(3 * chances["w0"])
    rng = random.Random(4)
    picks = [choose(works, Settings(palette=Palette.WARM), today=TODAY, season="winter", rng=rng) for _ in range(400)]
    share = sum(p.id in palette_matches(works, Palette.WARM) for p in picks) / len(picks)
    assert 0.4 < share < 0.65  # a quarter of the works, three times as likely: about half the picks
    assert any("warm palette" in p.reason for p in picks)


def test_palette_only_leaves_out_the_rest():
    works = coloured_works()
    dark = candidates(works, Settings(palette=Palette.DARK, palette_only=True), today=TODAY, season="winter")
    assert ids(dark) == {"w0", "w1", "w2"}
    everything_hidden = candidates(
        works, Settings(palette=Palette.DARK, palette_only=True), today=TODAY, season="winter", exclude=ids(dark)
    )
    assert everything_hidden is None  # no dark work left: nothing to choose
    # With no palette, palette_only changes nothing.
    assert ids(candidates(works, Settings(palette_only=True), today=TODAY, season="winter")) == ids(
        candidates(works, Settings(), today=TODAY, season="winter")
    )


def test_only_subjects_overrides_the_switches():
    works = [
        Work("forest", subjects=frozenset({"nature"})),
        Work("square", subjects=frozenset({"cityscape", "people"})),
        Work("apples", subjects=frozenset({"still_life"})),
    ]
    off = Settings(subjects={"nature": True, "cityscape": True, "still_life": True, "people": False})
    assert ids(candidates(works, off, today=TODAY, season="winter")) == {"forest", "apples"}
    only = Settings(subjects=off.subjects, only_subjects=frozenset({"cityscape"}))
    assert ids(candidates(works, only, today=TODAY, season="winter")) == {"square"}
