"""Basemap tiles: which tiles a window needs, the disk cache, and the endpoint that serves only those."""
import httpx
import pytest
from fastapi.testclient import TestClient

from conftest import feeds, make_client
from fresnel import basemap
from fresnel.app import create_app
from fresnel.relay import Relay

PNG = basemap.PNG + b"tile"


def test_a_window_needs_a_handful_of_tiles_and_the_centre_is_in_the_middle():
    p = basemap.plan(39.1, -94.6, 50, 30)
    assert 1 <= len(p["tiles"]) <= basemap.MAX_TILES
    u, v = basemap.project(p, 39.1, -94.6)
    assert (round(u, 3), round(v, 3)) == (0.5, 0.5)
    x0, y0, x1, y1 = p["view"]
    assert (x1 - x0) / (y1 - y0) == pytest.approx(50 / 30, rel=0.01)  # a true 50 x 30 nm window


def test_a_huge_window_gets_a_coarser_zoom_not_more_tiles():
    p = basemap.plan(39.1, -94.6, 140, 140)
    assert len(p["tiles"]) <= basemap.MAX_TILES and p["z"] >= basemap.MIN_Z


def tile_feed(counter, body=PNG, status=200):
    def handler(request):
        counter.append(str(request.url))
        return httpx.Response(status, content=body)
    return handler


@pytest.mark.asyncio
async def test_a_tile_is_fetched_once_and_then_served_from_disk(tmp_path):
    seen = []
    bm = basemap.Basemap(make_client(data={**feeds(), "tile.openstreetmap.org": tile_feed(seen)}), tmp_path)
    assert await bm.tile(8, 60, 100) == PNG
    assert await bm.tile(8, 60, 100) == PNG
    assert seen == ["https://tile.openstreetmap.org/8/60/100.png"]


@pytest.mark.asyncio
async def test_a_bad_tile_is_never_stored_and_is_not_retried_at_once(tmp_path):
    seen = []
    bm = basemap.Basemap(make_client(data={**feeds(), "tile.openstreetmap.org": tile_feed(seen, body=b"<html>blocked</html>")}), tmp_path)
    assert await bm.tile(8, 60, 100) is None
    assert await bm.tile(8, 60, 100) is None
    assert len(seen) == 1 and not list(tmp_path.rglob("*.png"))


def app_for(config, clock, tmp_path, seen):
    data = {**feeds(), "tile.openstreetmap.org": tile_feed(seen)}
    relay = Relay(config, client=make_client(data=data), now=clock)
    return relay, TestClient(create_app(config, relay=relay, start_background=False))


@pytest.mark.asyncio
async def test_the_endpoint_serves_only_tiles_of_windows_being_shown(config, clock, tmp_path):
    seen = []
    relay, api = app_for(config, clock, tmp_path, seen)
    plan = relay.sources["adsb_airspace"].plan()
    x, y = plan["tiles"][0]
    with api:
        assert api.get(f"/v1/map/{plan['z']}/{x}/{y}.png").status_code == 404  # nothing is being shown before the first fetch
        await relay.refresh("adsb_airspace")
        ok = api.get(f"/v1/map/{plan['z']}/{x}/{y}.png")
        assert ok.status_code == 200 and ok.headers["content-type"] == "image/png" and ok.content == PNG
        assert api.get(f"/v1/map/{plan['z']}/{x + 50}/{y}.png").status_code == 404
        assert api.get(f"/v1/map/{plan['z'] - 1}/{x}/{y}.png").status_code == 404
        assert len(seen) == 1


@pytest.mark.asyncio
async def test_another_place_the_owner_is_viewing_gets_its_own_tiles(config, clock, tmp_path):
    import dataclasses
    from fresnel.config import SourceCfg
    from fresnel.sources import REGISTRY
    seen = []
    relay, api = app_for(config, clock, tmp_path, seen)
    owner = relay.sources["adsb_airspace"]
    elsewhere = config.location.model_copy(update={"lat": 33.75, "lon": -84.39})
    other = REGISTRY["adsb_airspace"](SourceCfg(), dataclasses.replace(owner.ctx, location=elsewhere))
    await other.fetch()
    z = other.plan()["z"]
    tiles = other.plan()["tiles"]
    assert tiles and tiles != owner.plan()["tiles"]
    with api:
        x, y = tiles[0]
        assert api.get(f"/v1/map/{z}/{x}/{y}.png").status_code == 200
