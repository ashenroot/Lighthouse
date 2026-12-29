"""Overhead aircraft (adsb.fi): quiet skies, emergencies, loitering, and what is never published."""
import json
from datetime import timedelta

import httpx
import pytest

from conftest import adsb_feed, feeds, make_client
from fresnel.config import SourceCfg
from fresnel.relay import Relay
from fresnel.sources.adsb_airspace import AdsbAirspace

LAT, LON = 39.1012, -94.5783  # the configured place; the relay publishes it rounded to 39.1, -94.6


def plane(hex="a1b2c3", dx=0.0, dy=0.0, alt=8000, gs=250, trk=90, squawk="1200", emergency="none", **extra):
    """An aircraft dx nm east and dy nm north of the rounded centre (39.1, -94.6)."""
    from math import cos, radians
    lat = 39.1 + dy / 60
    lon = -94.6 + dx / (60 * cos(radians(39.1)))
    return {"hex": hex, "flight": "SWA123  ", "r": "N12345", "t": "B738", "alt_baro": alt, "gs": gs, "track": trk, "squawk": squawk,
            "emergency": emergency, "lat": lat, "lon": lon, "seen_pos": 0.4, **extra}


async def run(config, clock, rows, client=None, **params):
    if params:
        config.sources["adsb_airspace"] = SourceCfg(params=params)
    data = feeds()
    data["opendata.adsb.fi"] = adsb_feed(rows, clock=clock)
    r = Relay(config, client=client or make_client(data=data), now=clock)
    await r.refresh("adsb_airspace")
    return r, r.envelope("adsb_airspace")


@pytest.mark.asyncio
async def test_a_quiet_sky_is_nominal_and_counts_aircraft(config, clock):
    _, env = await run(config, clock, [plane("a1", 5, 2), plane("a2", -9, 4, alt=2000), plane("a3", 12, -8, alt=34000)])
    assert env["status"] == "nominal"
    assert env["summary"] == "3 aircraft in view, 1 below 3,000 ft"
    d = env["data"]
    assert (d["count"], d["low"], d["width_nm"], d["height_nm"]) == (3, 1, 50.0, 30.0)
    assert [a["i"] for a in d["aircraft"]] == [0, 1, 2]
    assert all(0 <= a["u"] <= 1 and 0 <= a["v"] <= 1 for a in d["aircraft"])
    assert [a["state"] for a in d["aircraft"]] == ["normal", "low", "normal"]  # nearest first


@pytest.mark.asyncio
async def test_the_broadcast_identity_is_listed_but_the_hex_and_the_exact_place_are_not(config, clock):
    asked = []
    data = feeds()
    data["opendata.adsb.fi"] = adsb_feed([plane("abc123", 3, 3, squawk="7700")], clock=clock, seen_requests=asked)
    r = Relay(config, client=make_client(data=data), now=clock)
    await r.refresh("adsb_airspace")
    text = json.dumps(r.envelope("adsb_airspace"))
    for secret in ("abc123", "39.1012", "-94.5783"):
        assert secret not in text
    a = r.envelope("adsb_airspace")["data"]["aircraft"][0]
    assert (a["call"], a["reg"], a["type"]) == ("SWA123", "N12345", "B738")
    assert asked and "/lat/39.1/lon/-94.6/dist/30" in asked[0]  # asked about the rounded centre, not the exact one


@pytest.mark.asyncio
async def test_an_emergency_squawk_turns_it_active_and_says_where(config, clock):
    _, env = await run(config, clock, [plane("a1", 0, 0), plane("a2", 7, 7, alt=8000, squawk="7700")])
    assert env["status"] == "active"
    assert env["summary"] == "Squawk 7700 (emergency) 10 nm NE at 8,000 ft"
    assert [a["state"] for a in env["data"]["aircraft"]] == ["normal", "emergency"]


@pytest.mark.asyncio
async def test_the_transponders_own_emergency_flag_counts_but_lifeguard_does_not(config, clock):
    _, env = await run(config, clock, [plane("a1", 0, 6, emergency="lifeguard"), plane("a2", -6, 0, emergency="nordo")])
    assert env["status"] == "active" and env["summary"].startswith("(radio failure) 6 nm W")
    _, env = await run(config, clock, [plane("a1", 0, 6, emergency="lifeguard")])
    assert env["status"] == "nominal"


@pytest.mark.asyncio
async def test_squawks_are_configurable(config, clock):
    _, env = await run(config, clock, [plane("a1", 3, 3, squawk="7600")], squawks=["7700"])
    assert env["status"] == "nominal"


@pytest.mark.asyncio
async def test_aircraft_on_the_ground_stale_positions_and_the_outside_of_the_view_are_left_out(config, clock):
    rows = [plane("a1", 2, 2, alt="ground"), plane("a2", 3, 3, seen_pos=120), plane("a3", 40, 0), {"hex": "a4", "alt_baro": 5000}, plane("a5", 1, 1)]
    _, env = await run(config, clock, rows)
    assert env["data"]["count"] == 1


def circling(t, hex="c0ffee", alt=1800, r=1.0):
    """A position on a 1 nm circle, a quarter turn per minute."""
    from math import cos, pi, sin
    return plane(hex, r * cos(t * pi / 2), r * sin(t * pi / 2), alt=alt, gs=60)


async def orbit(config, clock, minutes, rows_at, **params):
    config.sources["adsb_airspace"] = SourceCfg(interval=60, params=params)  # the loiter clock counts real time, so poll as fast as the test steps
    current = {"t": 0}
    data = feeds()
    data["opendata.adsb.fi"] = adsb_feed(lambda req: rows_at(current["t"]), clock=clock)
    r = Relay(config, client=make_client(data=data), now=clock)
    for t in range(minutes + 1):
        current["t"] = t
        await r.refresh("adsb_airspace")
        clock.t += timedelta(seconds=60)
    return r.envelope("adsb_airspace")


@pytest.mark.asyncio
async def test_an_aircraft_low_and_circling_for_the_whole_window_turns_it_active(config, clock):
    env = await orbit(config, clock, 10, lambda t: [circling(t), plane("a2", 10, 10)])
    assert env["status"] == "active"
    assert env["summary"] == "Aircraft low and circling overhead for 10+ min"
    assert [a["state"] for a in env["data"]["aircraft"]][0] == "loiter"
    assert "c0ffee" not in json.dumps(env)


@pytest.mark.asyncio
async def test_it_stays_nominal_before_the_window_has_passed(config, clock):
    env = await orbit(config, clock, 9, lambda t: [circling(t)])
    assert env["status"] == "nominal"


@pytest.mark.asyncio
async def test_a_high_aircraft_or_one_flying_straight_through_is_not_loitering(config, clock):
    high = await orbit(config, clock, 11, lambda t: [circling(t, alt=9000)])
    assert high["status"] == "nominal"
    straight = await orbit(config, clock, 11, lambda t: [plane("c0ffee", -10 + 2 * t, 0, alt=1800, gs=120)])
    assert straight["status"] == "nominal"


@pytest.mark.asyncio
async def test_a_gap_in_the_track_starts_the_clock_over(config, clock):
    env = await orbit(config, clock, 14, lambda t: [circling(t)] if t not in (5, 6, 7, 8) else [])
    assert env["status"] == "nominal"


@pytest.mark.asyncio
async def test_ignore_near_silences_a_known_airfield(config, clock):
    env = await orbit(config, clock, 12, lambda t: [circling(t)], ignore_near=[[0, 0]])
    assert env["status"] == "nominal"


@pytest.mark.asyncio
async def test_a_failed_fetch_is_unknown_and_never_an_empty_sky(config, clock):
    config.sources["adsb_airspace"] = SourceCfg()
    r = Relay(config, client=make_client(fail=True), now=clock)
    await r.refresh("adsb_airspace")
    env = r.envelope("adsb_airspace")
    assert env["status"] == "unknown" and env["fetch"]["ok"] is False
    assert "39.1" not in json.dumps(env)


@pytest.mark.asyncio
async def test_a_feed_with_the_wrong_shape_or_a_stale_clock_fails_visibly(config, clock):
    data = feeds()
    data["opendata.adsb.fi"] = {"error": "rate limited"}
    r = Relay(config, client=make_client(data=data), now=clock)
    await r.refresh("adsb_airspace")
    assert r.envelope("adsb_airspace")["status"] == "unknown"
    data["opendata.adsb.fi"] = adsb_feed([plane()], clock=clock, now_offset_s=-600)
    r = Relay(config, client=make_client(data=data), now=clock)
    await r.refresh("adsb_airspace")
    env = r.envelope("adsb_airspace")
    assert env["status"] == "unknown" and "out of step" in env["fetch"]["error"]


@pytest.mark.asyncio
async def test_a_visitors_zip_view_gets_its_own_picture_and_map(tmp_path, clock):
    from conftest import feeds as feed_set
    from fresnel.config import Config
    config = Config.model_validate({
        "location": {"name": "Kansas City, MO", "lat": 39.1012, "lon": -94.5783, "state": "MO", "county_fips": "29095"},
        "server": {"data_dir": str(tmp_path / "data")}, "sources": {"faa_airports": {"params": {"airports": ["mci"]}}}})
    data = feed_set()
    data["opendata.adsb.fi"] = adsb_feed(lambda req: [{"hex": "abc123", "flight": "N1", "t": "C172", "alt_baro": 4000, "gs": 100, "track": 90,
                                                      "lat": float(str(req.url).split("/lat/")[1].split("/")[0]), "lon": float(str(req.url).split("/lon/")[1].split("/")[0]), "seen_pos": 1}] if "/lat/" in str(req.url) else [], clock=clock, shape="aircraft")
    relay = Relay(config, client=make_client(data=data), now=clock)
    snap = await relay.places.snapshot("30213", False, "203.0.113.5")  # Fulton County, GA
    env = snap["sources"]["adsb_airspace"]
    assert env["fetch"]["ok"] and env["data"]["count"] == 1 and env["data"]["map"]["tiles"]
    assert "adsb_airspace" not in {item["id"] for item in snap["linked"]}
    assert relay.basemap.allowed(env["data"]["map"]["z"], *env["data"]["map"]["tiles"][0])  # the visitor's window can be drawn
    assert relay.places.ttl("adsb_airspace", False) == 300  # reused for five minutes per place


@pytest.mark.asyncio
async def test_loitering_needs_several_fixes_not_two(config, clock):
    env = await orbit(config, clock, 10, lambda t: [circling(t)] if t in (0, 10) else [])
    assert env["status"] == "nominal"


@pytest.mark.asyncio
async def test_an_emergency_just_outside_the_picture_is_named_but_not_drawn(config, clock):
    _, env = await run(config, clock, [plane("a1", 0, 0), plane("a2", 0, 20, squawk="7700")])
    assert env["status"] == "active" and env["summary"].startswith("Squawk 7700 (emergency) 20 nm N")
    assert env["data"]["count"] == 1 and len(env["data"]["aircraft"]) == 1


@pytest.mark.asyncio
async def test_callsigns_from_the_air_cannot_carry_markup(config, clock):
    _, env = await run(config, clock, [plane("a1", 1, 1, flight="<b>X</b>&Y", r="N1\"2")])
    a = env["data"]["aircraft"][0]
    assert a["call"] == "bXbY" and a["reg"] == "N12"


@pytest.mark.asyncio
async def test_the_map_window_is_published_with_its_attribution(config, clock):
    _, env = await run(config, clock, [])
    m = env["data"]["map"]
    assert m["attribution"] == "© OpenStreetMap contributors"
    assert m["tiles"] and all(len(t) == 2 for t in m["tiles"]) and len(m["view"]) == 4


@pytest.mark.asyncio
async def test_each_aircraft_says_which_status_lines_it_counts_toward(config, clock):
    rows = [plane("a1", 1, 1, alt=2000, squawk="7700"), plane("a2", 2, 2, emergency="nordo"), plane("a3", 3, 3, alt=2500), plane("a4", 4, 4)]
    _, env = await run(config, clock, rows)
    by_call = {a["i"]: a["tags"] for a in env["data"]["aircraft"]}
    assert by_call == {0: ["7700", "low"], 1: ["flag"], 2: ["low"], 3: []}
    assert sorted(e["key"] for e in env["data"]["emergencies"]) == ["7700", "flag"]


@pytest.mark.asyncio
async def test_a_rate_limit_is_waited_out_and_shown_as_unknown(config, clock):
    import httpx
    data = feeds()
    data["opendata.adsb.fi"] = lambda request: httpx.Response(429, headers={"retry-after": "600"})
    relay = Relay(config, client=make_client(data=data), now=clock)
    await relay.refresh("adsb_airspace")
    env = relay.envelope("adsb_airspace")
    assert env["status"] == "unknown" and "request limit is reached; asking again in 10 min" in relay.states["adsb_airspace"].error
    assert relay._recheck["adsb_airspace"] == 630


def test_the_default_rate_stays_under_the_providers_daily_allowance(config):
    interval = AdsbAirspace.default_interval
    assert 86400 / interval <= 86400  # adsb.fi allows one request a second


@pytest.mark.asyncio
async def test_adsb_fis_area_shape_is_read_and_its_clock_is_in_seconds(config, clock):
    data = feeds()
    data["opendata.adsb.fi"] = adsb_feed([plane("abc123", 3, 3)], clock=clock, shape="aircraft")
    r = Relay(config, client=make_client(data=data), now=clock)
    await r.refresh("adsb_airspace")
    env = r.envelope("adsb_airspace")
    assert env["status"] == "nominal" and env["data"]["count"] == 1
    data["opendata.adsb.fi"] = adsb_feed([plane("abc123", 3, 3)], clock=clock, shape="aircraft", now_offset_s=-3600)
    r = Relay(config, client=make_client(data=data), now=clock)
    await r.refresh("adsb_airspace")
    assert "out of step" in r.states["adsb_airspace"].error


@pytest.mark.asyncio
async def test_adsb_fi_requests_from_any_source_are_spaced_apart(monkeypatch):
    import asyncio
    import time
    from fresnel.sources import adsb_airspace as mod
    monkeypatch.setattr(mod, "GAP_S", 0.2)
    monkeypatch.setattr(mod, "_next_slot", 0.0)
    stamps = []
    client = httpx.AsyncClient(transport=httpx.MockTransport(lambda request: stamps.append(time.monotonic()) or httpx.Response(200, json={})))
    await asyncio.gather(*(mod.throttled_get(client, "https://opendata.adsb.fi/api/v2/mil") for _ in range(3)))
    assert all(b - a >= 0.18 for a, b in zip(stamps, stamps[1:]))


def test_relays_on_one_machine_share_the_request_gate(tmp_path):
    from fresnel.sources.adsb_airspace import reserve_slot
    gate = str(tmp_path / "adsbfi.gate")
    assert reserve_slot(gate, 1.2, 100.0) == 100.0  # one relay's request
    assert reserve_slot(gate, 1.2, 100.0) == pytest.approx(101.2)  # another relay's, at the same instant, queues behind it
    assert reserve_slot(gate, 1.2, 100.5) == pytest.approx(102.4)
    assert reserve_slot(gate, 1.2, 200.0) == 200.0  # an idle gate does not delay anyone


@pytest.mark.asyncio
async def test_the_gate_file_is_used_when_systemd_provides_a_runtime_folder(tmp_path, monkeypatch):
    import fresnel.sources.adsb_airspace as mod
    monkeypatch.setenv("RUNTIME_DIRECTORY", str(tmp_path))
    monkeypatch.setattr(mod, "GAP_S", 1.2)
    monkeypatch.setattr(mod, "_next_slot", 0.0)  # hold_off below sets it; restored afterwards so no later test waits
    slept = []

    async def fake_sleep(s):
        slept.append(s)
    monkeypatch.setattr(mod.asyncio, "sleep", fake_sleep)
    client = httpx.AsyncClient(transport=httpx.MockTransport(lambda r: httpx.Response(200, json={})))
    await mod.throttled_get(client, "https://opendata.adsb.fi/api/v2/mil")
    await mod.throttled_get(client, "https://opendata.adsb.fi/api/v2/mil")  # a second relay, straight after
    assert len(slept) == 1 and 0 < slept[0] <= 1.2
    mod.hold_off(60)
    await mod.throttled_get(client, "https://opendata.adsb.fi/api/v2/mil")
    assert slept[-1] > 55  # told to stop: nobody asks for a minute


@pytest.mark.asyncio
async def test_military_aircraft_are_flagged_from_the_database_flag(config, clock):
    _, env = await run(config, clock, [plane("a1", 5, 2, dbFlags=1), plane("a2", -9, 4, dbFlags=8), plane("a3", 12, -8)])
    d = env["data"]
    assert [a["mil"] for a in d["aircraft"]] == [True, False, False] and d["military"] == 1  # bit 0 only; the privacy flag (8) is not military
    assert d["aircraft"][0]["tags"] == ["mil"] and env["status"] == "nominal"  # flagged, not alarming
