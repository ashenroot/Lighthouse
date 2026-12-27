"""Traffic metrics: what is counted, what is kept out, what is never written down, and who may read it."""
import json

import pytest
from fastapi.testclient import TestClient

from conftest import make_client
from fresnel import metrics
from fresnel.app import create_app
from fresnel.relay import Relay

CHROME = "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/120.0 Safari/537.36"
IPHONE = "Mozilla/5.0 (iPhone; CPU iPhone OS 17_0 like Mac OS X) AppleWebKit/605.1.15 (KHTML, like Gecko) Version/17.0 Mobile/15E148 Safari/604.1"


@pytest.fixture
def site(config, clock, tmp_path):
    board = tmp_path / "board"
    board.mkdir()
    (board / "index.html").write_text("<!doctype html><title>x</title>")
    config.server.board_dir = str(board)
    relay = Relay(config, client=make_client(), now=clock)
    owner = relay.tokens.add("me", ["admin"], {"admin", "brief"})
    with TestClient(create_app(config, relay=relay, start_background=False)) as c:
        yield relay, c, owner


def report(relay, days=1):
    return relay.metrics.report(days)


def test_the_user_agent_is_sorted_into_robot_browser_system_and_device():
    assert metrics.classify(CHROME) == {"bot": False, "browser": "Chrome", "system": "Windows", "device": "Desktop"}
    assert metrics.classify(IPHONE) == {"bot": False, "browser": "Safari", "system": "iOS", "device": "Mobile"}
    assert metrics.classify("")["bot"] and metrics.classify("curl/8.0")["bot"] and metrics.classify("Googlebot/2.1")["bot"]


def test_a_visit_is_one_visitor_one_visit_and_one_page_load(site):
    relay, c, _ = site
    h = {"User-Agent": CHROME, "Referer": "https://news.example.org/story"}
    assert c.get("/", headers=h).status_code == 200
    c.get("/v1/snapshot", headers=h)
    c.get("/v1/snapshot", headers=h)
    d = report(relay)
    t = d["totals"]
    assert (d["days"][0]["visitors"], t["visits"], t["page_loads"], t["api_requests"]) == (1, 1, 1, 2)
    assert d["top"]["referrers"] == [["news.example.org", 1]] and d["top"]["browsers"] == [["Chrome", 1]]
    assert d["top"]["devices"] == [["Desktop", 1]] and sum(d["hours"]) == 1


def test_different_browsers_are_different_visitors_and_a_long_gap_is_a_new_visit(site, monkeypatch):
    relay, c, _ = site
    c.get("/", headers={"User-Agent": CHROME}); c.get("/", headers={"User-Agent": IPHONE})
    assert report(relay)["days"][0]["visitors"] == 2
    real = metrics.time.time
    monkeypatch.setattr(metrics.time, "time", lambda: real() + 2 * 3600)
    c.get("/", headers={"User-Agent": CHROME})
    t = report(relay)
    assert t["days"][0]["visitors"] == 2 and t["totals"]["visits"] == 3


def test_robots_the_owner_and_your_own_addresses_stay_out_of_the_visitor_numbers(site, config):
    relay, c, owner = site
    c.get("/", headers={"User-Agent": "Googlebot/2.1"})
    c.get("/v1/snapshot", headers={"User-Agent": CHROME, "Authorization": f"Bearer {owner}"})
    config.metrics.ignore_ips = ["203.0.113.0/24"]
    c.get("/", headers={"User-Agent": CHROME, "X-Forwarded-For": "203.0.113.9"})  # not from the proxy, so the header is not believed
    t = report(relay)
    assert t["totals"]["bot_requests"] == 1 and t["totals"]["owner_requests"] == 1
    assert t["days"][0]["visitors"] == 1  # the third request came from "testclient", not the ignored range


def test_zip_lookups_and_map_tiles_and_probes_are_counted_separately(site):
    relay, c, _ = site
    h = {"User-Agent": CHROME}
    c.get("/v1/snapshot", headers={**h, "X-Lighthouse-Zip": "30301"})
    c.get("/v1/map/9/1/1.png", headers=h)
    c.get("/.env", headers=h)
    d = report(relay)
    assert d["totals"]["zip_lookups"] == 1 and d["totals"]["tiles"] == 1
    assert d["top"]["not_found"] == [["/.env", 1]]


def test_nothing_that_identifies_a_visitor_is_written_to_disk(site, tmp_path):
    relay, c, _ = site
    c.get("/", headers={"User-Agent": CHROME + " uniquemarker42"})
    relay.metrics.flush()
    files = list((tmp_path / "data" / "metrics").glob("*.json"))
    assert files
    text = "".join(f.read_text() for f in files)
    assert "testclient" not in text and "uniquemarker42" not in text and "Mozilla" not in text
    assert set(json.loads(text)) >= {"visitors", "visits", "hours", "referrers"}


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
        c.get("/v1/snapshot", headers={"User-Agent": CHROME})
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
    again = Relay(config, client=make_client(), now=clock)
    assert again.metrics.report(1)["fetches"]["x"] == [1, 0]


def test_your_own_addresses_are_not_counted(config, clock, tmp_path):
    config.metrics.ignore_ips = ["203.0.113.0/24"]
    m = metrics.Metrics(tmp_path / "m", config.metrics, clock)
    call = dict(path="/", method="GET", status=200, agent=CHROME, referrer="", host="x", country=None, owner=False, zip_lookup=False)
    m.request(address="203.0.113.9", **call)
    m.request(address="198.51.100.7", **call)
    t = m.report(1)
    assert t["days"][0]["visitors"] == 1 and t["totals"]["owner_requests"] == 1
