import json
from datetime import timedelta

import httpx
import pytest

from conftest import adsb_feed, feeds, make_client
from fresnel.config import SourceCfg
from fresnel.relay import Relay
from fresnel.sources.mil_air import MilAir, miles, role_of

CUBA = {"name": "Cuba & Florida Straits", "lat": 22.5, "lon": -80.0, "radius_nm": 300}
GULF = {"name": "Gulf of Mexico", "lat": 26.0, "lon": -90.0, "radius_nm": 300}


def jet(hex, t="F16", lat=22.5, lon=-80.0, **kw):
    return {"hex": hex, "t": t, "lat": lat, "lon": lon, "alt_baro": 25000, "seen_pos": 1.0, **kw}


def relay_with(config, clock, rows, **params):
    config.sources["mil_air"] = SourceCfg(params=params)
    data = feeds()
    data["opendata.adsb.fi"] = adsb_feed(rows, clock=clock)
    return Relay(config, client=make_client(data=data), now=clock)


async def poll(r, clock, hours, rows_at, per_hour=3):
    """Fetch per_hour times in each of `hours` hours; rows_at(hour_index) gives the aircraft."""
    for h in range(hours):
        r.rows = rows_at(h)
        for _ in range(per_hour):
            await r.refresh("mil_air")
            clock.t += timedelta(minutes=20)


def test_types_sort_into_roles():
    assert role_of({"t": "C30J"}) == "transport" and role_of({"t": "K35R"}) == "tanker" and role_of({"t": "F35"}) == "fighter"
    assert role_of({"t": "P8"}) == "patrol" and role_of({"t": "ZZZZ"}) == "other" and role_of({}) == "other"
    assert role_of({"t": "ZZZZ", "category": "A7"}) == "helicopter"


def test_distance_in_nautical_miles():
    assert abs(miles(0, 0, 1, 0) - 60) < 0.5


@pytest.mark.asyncio
async def test_counts_the_worldwide_total_and_each_region(config, clock):
    rows = [jet("a1", "K35R"), jet("a2", "F16", lat=23, lon=-81), jet("a3", "C17", lat=26, lon=-90), jet("a4", "F16", lat=59, lon=-149)]
    r = relay_with(config, clock, rows, regions=[CUBA, GULF])
    await r.refresh("mil_air")
    env = r.envelope("mil_air")
    by = {s["name"]: s for s in env["data"]["series"]}
    assert env["status"] == "nominal" and env["data"]["airborne"] == 4
    assert by["Worldwide"]["count"] == 4
    assert by["Cuba & Florida Straits"]["count"] == 2 and by["Cuba & Florida Straits"]["roles"] == {"tanker": 1, "fighter": 1}
    assert by["Gulf of Mexico"]["count"] == 1 and by["Gulf of Mexico"]["roles"] == {"transport": 1}
    assert env["data"]["learning"] is True and "learning" in env["summary"]


@pytest.mark.asyncio
async def test_aircraft_on_the_ground_or_long_unheard_are_not_airborne(config, clock):
    rows = [jet("a1"), jet("a2", alt_baro="ground"), jet("a3", seen_pos=300), {"hex": "a4", "t": "F16"}]
    r = relay_with(config, clock, rows)
    await r.refresh("mil_air")
    assert r.envelope("mil_air")["data"]["airborne"] == 1


@pytest.mark.asyncio
async def test_a_feed_with_nothing_airborne_fails_visibly(config, clock):
    r = relay_with(config, clock, [])
    await r.refresh("mil_air")
    assert r.envelope("mil_air")["status"] == "unknown"


@pytest.mark.asyncio
async def test_bad_shape_stale_clock_and_rate_limit_fail_visibly(config, clock):
    for payload in ({"ac": "no"}, {"total": 3}):
        data = feeds()
        data["opendata.adsb.fi"] = lambda request, p=payload: p
        r = Relay(config, client=make_client(data=data), now=clock)
        await r.refresh("mil_air")
        assert r.envelope("mil_air")["status"] == "unknown"
    config.sources["mil_air"] = SourceCfg()
    data = feeds()
    data["opendata.adsb.fi"] = adsb_feed([jet("a1")], clock=clock, now_offset_s=-3600)
    r = Relay(config, client=make_client(data=data), now=clock)
    await r.refresh("mil_air")
    assert "out of step" in r.states["mil_air"].error
    data["opendata.adsb.fi"] = lambda request: httpx.Response(429, headers={"retry-after": "600"})
    r = Relay(config, client=make_client(data=data), now=clock)
    await r.refresh("mil_air")
    assert r._recheck["mil_air"] == 630


@pytest.mark.asyncio
async def test_a_bad_region_is_reported(config, clock):
    r = relay_with(config, clock, [jet("a1")], regions=[{"name": "x", "lat": 99, "lon": 0}])
    await r.refresh("mil_air")
    assert "regions" in r.states["mil_air"].error


def steady(extra=0, tankers=0):
    """Four fighters in the Straits all week; `extra` more fighters and `tankers` tankers later."""
    return [jet(f"f{i}") for i in range(4 + extra)] + [jet(f"k{i}", "K35R") for i in range(tankers)]


async def run_days(config, clock, days, later, params=None):
    r = relay_with(config, clock, lambda req: r.rows, regions=[CUBA], **(params or {}))
    r.rows = steady()
    await poll(r, clock, days * 24, lambda h: steady())
    r.rows = later
    for _ in range(3):  # the hour of the change
        await r.refresh("mil_air")
        clock.t += timedelta(minutes=1)
    return r.envelope("mil_air")


@pytest.mark.asyncio
async def test_a_week_of_normal_traffic_stays_nominal_and_learns(config, clock):
    env = await run_days(config, clock, 7, steady())
    assert env["status"] == "nominal" and env["data"]["learning"] is False
    straits = next(s for s in env["data"]["series"] if s["name"] == CUBA["name"])
    assert straits["usual"] == 4.0 and len(straits["trend"]) == 336


@pytest.mark.asyncio
async def test_a_jump_over_the_usual_turns_active_after_the_baseline_is_learned(config, clock):
    env = await run_days(config, clock, 7, steady(extra=8))
    assert env["status"] == "active"
    assert env["data"]["surges"][0]["series"] in {"Worldwide", CUBA["name"]} and "usual" in env["summary"]


@pytest.mark.asyncio
async def test_a_small_rise_is_not_a_surge(config, clock):
    env = await run_days(config, clock, 7, steady(extra=2))  # +2 aircraft, under the +5 minimum
    assert env["status"] == "nominal"


@pytest.mark.asyncio
async def test_tankers_are_judged_on_their_own(config, clock):
    env = await run_days(config, clock, 7, steady(tankers=4))  # 4 aircraft more in total but 4 tankers where there were none
    surged = {(s["series"], s["what"]) for s in env["data"]["surges"]}
    assert (CUBA["name"], "tankers") in surged


@pytest.mark.asyncio
async def test_no_surge_while_still_learning(config, clock):
    env = await run_days(config, clock, 2, steady(extra=20))
    assert env["status"] == "nominal" and env["data"]["learning"] is True


@pytest.mark.asyncio
async def test_history_survives_a_restart_and_a_damaged_file_starts_over(config, clock):
    r = relay_with(config, clock, [jet("a1"), jet("a2")])
    await r.refresh("mil_air")
    path = r.sources["mil_air"].history.path
    assert path.exists() and "a1" not in path.read_text()  # counts only, never aircraft
    again = Relay(config, client=make_client(data={**feeds(), "opendata.adsb.fi": adsb_feed([jet("a1")], clock=clock)}), now=clock)
    assert again.sources["mil_air"].history.hours
    path.write_text("{not json")
    third = Relay(config, client=make_client(), now=clock)
    assert third.sources["mil_air"].history.hours == {}


def test_the_default_rate_is_far_inside_the_providers_limit():
    assert MilAir.default_interval >= 60


@pytest.mark.asyncio
async def test_a_region_publishes_a_map_and_its_aircraft_without_hex_codes(config, clock):
    rows = [jet("a1b2c3", "K35R", flight="KING21  "), jet("zz9999", "F16", lat=23, lon=-81), jet("far000", "F16", lat=59, lon=-149)]
    granted = []
    r = relay_with(config, clock, rows, regions=[CUBA])
    r.sources["mil_air"].ctx.grant_tiles = lambda z, tiles: granted.append((z, tiles))
    await r.refresh("mil_air")
    env = r.envelope("mil_air")
    world, straits = env["data"]["series"]
    assert "map" not in world and len(world["aircraft"]) == 3 and all("u" not in a for a in world["aircraft"])
    assert straits["map"]["attribution"] and straits["map"]["tiles"] and granted == [(straits["map"]["z"], straits["map"]["tiles"])]
    assert {a["role"] for a in straits["aircraft"]} == {"tanker", "fighter"}
    tanker = next(a for a in straits["aircraft"] if a["role"] == "tanker")
    assert tanker["call"] == "KING21" and 0 <= tanker["u"] <= 1 and 0 <= tanker["v"] <= 1
    assert "a1b2c3" not in json.dumps(env) and "zz9999" not in json.dumps(env)


@pytest.mark.asyncio
async def test_both_adsb_fi_shapes_are_read(config, clock):
    for shape in ("ac", "aircraft"):
        config.sources["mil_air"] = SourceCfg()
        data = feeds()
        data["opendata.adsb.fi"] = adsb_feed([jet("a1")], clock=clock, shape=shape)
        r = Relay(config, client=make_client(data=data), now=clock)
        await r.refresh("mil_air")
        assert r.envelope("mil_air")["data"]["airborne"] == 1, shape
    data["opendata.adsb.fi"] = adsb_feed([jet("a1")], clock=clock, shape="aircraft", now_offset_s=-3600)
    r = Relay(config, client=make_client(data=data), now=clock)
    await r.refresh("mil_air")
    assert "out of step" in r.states["mil_air"].error


@pytest.mark.asyncio
async def test_each_aircraft_carries_what_it_broadcasts_and_its_country(config, clock):
    rows = [jet("ae1460", "C17", flight="RCH532  ", r="06-6162", desc="Boeing C-17A Globemaster III", ownOp="<b>USAF</b> 436th", track=91.4, gs=420.7),
            jet("0d0971", "B738", flight="FAM3526 ", r="XA-ASM", desc="BOEING 737-800"), jet("ffffff", "F16")]
    r = relay_with(config, clock, rows, regions=[CUBA])
    await r.refresh("mil_air")
    world, straits = r.envelope("mil_air")["data"]["series"]
    by = {a["reg"]: a for a in world["aircraft"] if a["reg"]}
    c17 = by["06-6162"]
    assert (c17["call"], c17["type"], c17["desc"], c17["country"], c17["role"], c17["trk"], c17["gs"]) == ("RCH532", "C17", "Boeing C-17A Globemaster III", "United States", "transport", 91, 420)
    assert c17["op"] == "bUSAF/b 436th"  # markup characters are stripped, never passed on
    assert by["XA-ASM"]["country"] == "Mexico"
    assert any(a["country"] is None for a in world["aircraft"])  # an address in no allocated block says nothing
    assert [a["i"] for a in world["aircraft"]] == list(range(len(world["aircraft"])))
    assert all("u" not in a for a in world["aircraft"]) and all("u" in a for a in straits["aircraft"])
    assert "ae1460" not in json.dumps(r.envelope("mil_air"))


CONUS_REGION = {"name": "Continental US", "area": "conus"}


@pytest.mark.asyncio
async def test_an_area_region_counts_what_is_inside_its_border(config, clock):
    rows = [jet("u1", "K35R", lat=41.9, lon=-87.6), jet("u2", "F16", lat=47.6, lon=-122.3), jet("u3", "C17", lat=40.8, lon=-73.0),
            jet("c1", "F16", lat=43.7, lon=-79.4), jet("c2", "F16", lat=23.1, lon=-82.4), jet("c3", "F16", lat=27.0, lon=-90.0), jet("c4", "F16", lat=61.2, lon=-149.9)]
    granted = []
    r = relay_with(config, clock, rows, regions=[CONUS_REGION])
    r.sources["mil_air"].ctx.grant_tiles = lambda z, tiles: granted.append((z, tiles))
    await r.refresh("mil_air")
    world, us = r.envelope("mil_air")["data"]["series"]
    assert world["count"] == 7 and us["count"] == 3 and us["roles"] == {"tanker": 1, "fighter": 1, "transport": 1}
    assert "radius_nm" not in us and us["outline"] and all(len(poly) >= 3 for poly in us["outline"])
    assert all(0 <= u <= 1 and 0 <= v <= 1 for poly in us["outline"] for u, v in poly)
    assert all(0 <= a["u"] <= 1 and 0 <= a["v"] <= 1 for a in us["aircraft"])
    x0, y0, x1, y1 = us["map"]["view"]
    assert (x1 - x0) / (y1 - y0) > 1.5  # wider than tall, like the country
    assert granted and len(granted[0][1]) <= 12


@pytest.mark.asyncio
async def test_circle_regions_keep_a_radius_and_no_outline(config, clock):
    r = relay_with(config, clock, [jet("a1")], regions=[CUBA])
    await r.refresh("mil_air")
    straits = r.envelope("mil_air")["data"]["series"][1]
    assert straits["radius_nm"] == 300 and "outline" not in straits


@pytest.mark.asyncio
async def test_bad_regions_are_reported(config, clock):
    for bad in ([{"name": "Nowhere", "area": "atlantis"}], [CUBA, CUBA], [{"name": "Worldwide", "area": "conus"}]):
        r = relay_with(config, clock, [jet("a1")], regions=bad)
        await r.refresh("mil_air")
        assert "regions" in r.states["mil_air"].error, bad
