# ABOUTME: Tests for reading the catalogue and its images from a URL or folder.
# ABOUTME: They cover validation, checksums, caching and one live fetch of the published catalogue.
import json

import pytest
from curator_helpers import entry, jpeg, write_catalog

from curator.catalog import CatalogError, CatalogSource

DEFAULT_CATALOG_URL = "https://fjwillemsen.com/frame-of-mind"


async def test_load_reads_the_works(catalog_dir):
    works = await CatalogSource(str(catalog_dir)).load()
    assert {w.id for w in works} == {"wave", "skaters", "snowfield", "harbour", "poppies", "bathers"}
    harbour = next(w for w in works if w.id == "harbour")
    assert harbour.label == "Harbour — Test Painter"
    assert harbour.description() == "A painting called harbour."


async def test_load_skips_entries_whose_names_could_leave_the_cache(tmp_path):
    good = entry("harbour")
    bad, body = entry("harbour")
    bad["id"] = "../evil"
    write_catalog(tmp_path, [good, (bad, body)])
    works = await CatalogSource(str(tmp_path)).load()
    assert [w.id for w in works] == ["harbour"]


async def test_load_rejects_an_unknown_schema_version(tmp_path):
    (tmp_path / "catalog.json").write_text(json.dumps({"schema_version": 2, "works": []}))
    with pytest.raises(CatalogError):
        await CatalogSource(str(tmp_path)).load()


async def test_fetch_image_copies_and_verifies(catalog_dir, tmp_path):
    source = CatalogSource(str(catalog_dir))
    work = (await source.load())[0]
    path = await source.fetch_image(work, tmp_path / "cache")
    assert path.read_bytes() == (catalog_dir / "images" / work.file).read_bytes()


async def test_fetch_image_rejects_a_checksum_mismatch(catalog_dir, tmp_path):
    source = CatalogSource(str(catalog_dir))
    harbour = next(w for w in await source.load() if w.id == "harbour")
    (catalog_dir / "images" / "harbour.jpg").write_bytes(jpeg((1, 2, 3)))
    with pytest.raises(CatalogError, match="checksum"):
        await source.fetch_image(harbour, tmp_path / "cache")


async def test_load_falls_back_to_the_cached_index(catalog_dir, tmp_path):
    cache = tmp_path / "cache" / "catalog.json"
    await CatalogSource(str(catalog_dir)).load(cache=cache)
    works = await CatalogSource(str(tmp_path / "missing")).load(cache=cache)
    assert len(works) == 6


async def test_load_raises_when_unreachable_and_nothing_is_cached(tmp_path):
    with pytest.raises(CatalogError):
        await CatalogSource(str(tmp_path / "missing")).load(cache=tmp_path / "cache" / "catalog.json")


@pytest.mark.network
async def test_the_published_catalogue_loads_and_serves_an_image(tmp_path):
    source = CatalogSource(DEFAULT_CATALOG_URL)
    works = await source.load()
    assert works
    path = await source.fetch_image(works[0], tmp_path)
    assert path.stat().st_size > 50_000
