# ABOUTME: Tests for reading the catalogue and its images from a URL or folder.
# ABOUTME: They cover validation, checksums, caching and one live fetch of the published catalogue.
import http.server
import json
import threading

import pytest
from curator_helpers import entry, jpeg, write_catalog

import curator.catalog
from curator.catalog import CatalogError, CatalogSource, unsafe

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


@pytest.mark.parametrize(
    "change",
    [
        {"title": ""},
        {"title": 5},
        {"title": None},
        {"artist": "Monet"},
        {"artist": {"name": ""}},
        {"artist": {}},
        {"tags": []},
        {"content": "none"},
        {"colors": [1]},
    ],
)
def test_an_entry_with_malformed_descriptive_fields_is_unsafe(change):
    data, _ = entry("harbour")
    assert unsafe(data) is None
    assert unsafe({**data, **change})


@pytest.mark.parametrize("absent", ["tags", "content", "colors"])
def test_optional_descriptive_fields_may_be_absent_or_null(absent):
    data, _ = entry("harbour")
    assert unsafe({**data, absent: None}) is None
    del data[absent]
    assert unsafe(data) is None


@pytest.mark.parametrize("body", ["[]", '"text"', "7", "null"])
async def test_load_rejects_a_catalogue_that_is_not_an_object(tmp_path, body):
    (tmp_path / "catalog.json").write_text(body)
    with pytest.raises(CatalogError):
        await CatalogSource(str(tmp_path)).load()


async def test_a_catalogue_without_usable_works_leaves_the_cached_index_alone(catalog_dir, tmp_path):
    cache = tmp_path / "cache" / "catalog.json"
    await CatalogSource(str(catalog_dir)).load(cache=cache)
    good = cache.read_bytes()
    (catalog_dir / "catalog.json").write_text(json.dumps({"schema_version": 1, "works": [{"id": "../evil"}]}))
    with pytest.raises(CatalogError, match="no usable works"):
        await CatalogSource(str(catalog_dir)).load(cache=cache)
    assert cache.read_bytes() == good


async def test_an_empty_catalogue_is_an_error(tmp_path):
    (tmp_path / "catalog.json").write_text(json.dumps({"schema_version": 1, "works": []}))
    with pytest.raises(CatalogError, match="no usable works"):
        await CatalogSource(str(tmp_path)).load()


@pytest.fixture
def flaky_host(catalog_dir):
    """A real local HTTP server that drops the first ``drops`` connections, then serves ``catalog_dir``."""
    state = {"drops": 0, "requests": 0, "statuses": []}

    class Handler(http.server.BaseHTTPRequestHandler):
        def do_GET(self):
            state["requests"] += 1
            if state["requests"] <= state["drops"]:
                self.close_connection = True
                self.connection.close()
                return
            if state["statuses"]:
                self.send_response(state["statuses"].pop(0))
                self.send_header("Content-Length", "0")
                self.end_headers()
                return
            body = (catalog_dir / self.path.lstrip("/")).read_bytes()
            self.send_response(200)
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def log_message(self, *args):
            pass

    server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    state["url"] = f"http://127.0.0.1:{server.server_port}"
    yield state
    server.shutdown()
    server.server_close()


async def test_load_survives_two_dropped_connections(flaky_host, monkeypatch):
    monkeypatch.setattr(curator.catalog, "RETRY_PAUSE", 0)
    flaky_host["drops"] = 2
    works = await CatalogSource(flaky_host["url"]).load()
    assert len(works) == 6
    assert flaky_host["requests"] == 3


async def test_load_gives_up_after_three_dropped_connections(flaky_host, monkeypatch):
    monkeypatch.setattr(curator.catalog, "RETRY_PAUSE", 0)
    flaky_host["drops"] = 3
    with pytest.raises(CatalogError):
        await CatalogSource(flaky_host["url"]).load()
    assert flaky_host["requests"] == 3


async def test_load_retries_a_503(flaky_host, monkeypatch):
    monkeypatch.setattr(curator.catalog, "RETRY_PAUSE", 0)
    flaky_host["statuses"] = [503, 502]
    assert len(await CatalogSource(flaky_host["url"]).load()) == 6


async def test_load_does_not_retry_a_404(flaky_host, monkeypatch):
    monkeypatch.setattr(curator.catalog, "RETRY_PAUSE", 0)
    flaky_host["statuses"] = [404]
    with pytest.raises(CatalogError):
        await CatalogSource(flaky_host["url"]).load()
    assert flaky_host["requests"] == 1


@pytest.mark.network
async def test_the_published_catalogue_loads_and_serves_an_image(tmp_path):
    source = CatalogSource(DEFAULT_CATALOG_URL)
    works = await source.load()
    assert works
    path = await source.fetch_image(works[0], tmp_path)
    assert path.stat().st_size > 50_000
