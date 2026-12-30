# ABOUTME: Shared fixtures for the curator tests: a clean environment, a six-work catalogue folder and a Curator factory.
# ABOUTME: Curators read a real catalogue folder and write real JSON files under pytest's tmp_path.
import pytest
from curator_helpers import NOW, entry, no_forecast, write_catalog


@pytest.fixture(autouse=True)
def clean_curator_env(monkeypatch):
    for name in (
        "CURATOR_LATITUDE",
        "CURATOR_LONGITUDE",
        "CURATOR_COUNTRY",
        "CURATOR_CHANGE_TIME",
        "CURATOR_CATALOG_URL",
    ):
        monkeypatch.delenv(name, raising=False)


@pytest.fixture
def catalog_dir(tmp_path):
    folder = tmp_path / "catalogue"
    write_catalog(
        folder,
        [
            entry("wave", tier="s"),
            entry("skaters", seasons=["winter"], weather=["freezing"]),
            entry("snowfield", seasons=["winter"], weather=["snow"]),
            entry("harbour"),
            entry("poppies", seasons=["summer"], weather=["sunny", "hot"]),
            entry("bathers", content={"nudity": True}),
        ],
    )
    return folder


@pytest.fixture
def make_curator(tmp_path, catalog_dir):
    from curator.catalog import CatalogSource
    from curator.manager import Curator

    def make(tv, forecast=no_forecast, data_dir=None):
        return Curator(
            data_dir=data_dir or tmp_path / "data",
            tv=tv,
            forecast=forecast,
            now=lambda: NOW,
            make_source=lambda url: CatalogSource(str(catalog_dir)),
        )

    return make
