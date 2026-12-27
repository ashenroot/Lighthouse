"""Relay metrics: what is counted, what is left out, and who may read it."""
import json

import pytest
from fastapi.testclient import TestClient

from conftest import make_client
from fresnel.app import create_app
from fresnel.relay import Relay


@pytest.fixture
def site(config, clock):
    relay = Relay(config, client=make_client(), now=clock)
    owner = relay.tokens.add("me", ["admin"], {"admin", "brief"})
    with TestClient(create_app(config, relay=relay, start_background=False)) as c:
        yield relay, c, owner


def test_api_use_zip_lookups_and_tiles_are_counted(site):
    relay, c, _ = site
    c.get("/v1/snapshot")
    c.get("/v1/snapshot", headers={"X-Lighthouse-Zip": "30301"})
    c.get("/v1/snapshot", headers={"X-Lighthouse-Zip": "30301"})
    c.get("/v1/snapshot", headers={"X-Lighthouse-Zip": "not-a-zip"})
    c.get("/v1/map/9/1/1.png")
    c.get("/v1/health")
    r = relay.metrics.report(1)
    assert r["totals"] == {"api_requests": 4, "zip_lookups": 2, "tiles": 1, "errors": 0}
    assert r["places"] == [["30301", 2]]


def test_the_owners_own_requests_and_the_metrics_endpoint_are_left_out(site):
    relay, c, owner = site
    c.get("/v1/snapshot", headers={"Authorization": f"Bearer {owner}"})
    c.get("/v1/metrics", headers={"Authorization": f"Bearer {owner}"})
    assert relay.metrics.report(1)["totals"]["api_requests"] == 0


def test_nothing_that_identifies_a_visitor_is_written_to_disk(site, tmp_path):
    relay, c, _ = site
    c.get("/v1/snapshot", headers={"User-Agent": "uniquemarker42", "X-Lighthouse-Zip": "30301"})
    relay.metrics.flush()
    files = list((tmp_path / "data" / "metrics").glob("*.json"))
    assert files
    text = "".join(f.read_text() for f in files)
    assert "testclient" not in text and "uniquemarker42" not in text
    assert set(json.loads(text)) == {"day", "api_requests", "zip_lookups", "tiles", "errors", "zips", "fetches"}


@pytest.mark.asyncio
async def test_failed_and_good_source_fetches_are_counted(config, clock, tmp_path):
    relay = Relay(config, client=make_client(fail=True), now=clock)
    await relay.refresh("adsb_airspace")
    other = config.model_copy(deep=True)
    other.server.data_dir = str(tmp_path / "other")
    ok = Relay(other, client=make_client(), now=clock)
    await ok.refresh("adsb_airspace")
    assert relay.metrics.report(1)["fetches"]["adsb_airspace"] == [0, 1]
    assert ok.metrics.report(1)["fetches"]["adsb_airspace"] == [1, 0]


def test_only_the_owner_can_read_it(site):
    relay, c, owner = site
    assert c.get("/v1/metrics").status_code == 401
    assert c.get("/v1/metrics", headers={"Authorization": "Bearer lh_nope"}).status_code == 403
    r = c.get("/v1/metrics?days=7", headers={"Authorization": f"Bearer {owner}"})
    assert r.status_code == 200 and len(r.json()["days"]) == 7 and r.headers["cache-control"] == "no-store"
    assert r.json()["timezone"] == "UTC"


def test_a_token_without_the_admin_slot_is_refused(site):
    relay, c, _ = site
    plain = relay.tokens.add("pusher", ["brief"], {"admin", "brief"})
    assert c.get("/v1/metrics", headers={"Authorization": f"Bearer {plain}"}).status_code == 403


def test_it_can_be_turned_off(config, clock, tmp_path):
    config.metrics.enabled = False
    relay = Relay(config, client=make_client(), now=clock)
    owner = relay.tokens.add("me", ["admin"], {"admin"})
    with TestClient(create_app(config, relay=relay, start_background=False)) as c:
        c.get("/v1/snapshot")
        assert c.get("/v1/metrics", headers={"Authorization": f"Bearer {owner}"}).status_code == 404
    assert not (tmp_path / "data" / "metrics").exists()


def test_old_days_are_deleted_and_the_record_survives_a_restart(config, clock, tmp_path):
    root = tmp_path / "data" / "metrics"
    root.mkdir(parents=True)
    (root / "2020-01-01.json").write_text("{}")
    relay = Relay(config, client=make_client(), now=clock)
    relay.metrics.fetch("x", True)
    relay.metrics.flush()
    assert not (root / "2020-01-01.json").exists()
    assert Relay(config, client=make_client(), now=clock).metrics.report(1)["fetches"]["x"] == [1, 0]


def test_the_board_may_load_a_configured_script_origin(config, clock, tmp_path):
    board = tmp_path / "b"
    board.mkdir()
    (board / "index.html").write_text("<!doctype html>")
    config.server.board_dir = str(board)
    with TestClient(create_app(config, relay=Relay(config, client=make_client(), now=clock), start_background=False)) as c:
        assert "script-src" not in c.get("/").headers["content-security-policy"]
    config.server.script_src = ["https://static.cloudflareinsights.com"]
    with TestClient(create_app(config, relay=Relay(config, client=make_client(), now=clock), start_background=False)) as c:
        assert "script-src 'self' https://static.cloudflareinsights.com;" in c.get("/").headers["content-security-policy"]
