"""GDACS global hazards."""
import pytest

from conftest import make_client
from fresnel.config import SourceCfg
from fresnel.relay import Relay

ITEM = """<item><title>t</title><link>http://www.gdacs.org/report.aspx?eventtype={kind}&amp;eventid={n}</link>
<pubDate>{mod}</pubDate><gdacs:datemodified>{mod}</gdacs:datemodified><gdacs:fromdate>{mod}</gdacs:fromdate>
<gdacs:iscurrent>{current}</gdacs:iscurrent><geo:Point><geo:lat>{lat}</geo:lat><geo:long>{lon}</geo:long></geo:Point>
<gdacs:eventtype>{kind}</gdacs:eventtype><gdacs:alertlevel>{level}</gdacs:alertlevel>
<gdacs:severity unit="M" value="5">Magnitude 5.1M</gdacs:severity><gdacs:population unit="" value="1">220 thousand in MMI VI</gdacs:population>
<gdacs:iso3>{iso}</gdacs:iso3><gdacs:country>{country}</gdacs:country></item>"""
FEED = ('<?xml version="1.0"?><rss version="2.0" xmlns:geo="http://www.w3.org/2003/01/geo/wgs84_pos#" xmlns:gdacs="http://www.gdacs.org">'
        "<channel>{items}</channel></rss>")


def item(n, kind="EQ", level="Green", country="Fiji", iso="FJI", lat=-18.0, lon=178.0, mod="Mon, 12 Oct 2026 07:25:32 GMT", current="true"):
    return ITEM.format(n=n, kind=kind, level=level, country=country, iso=iso, lat=lat, lon=lon, mod=mod, current=current)


def feed(*items):
    return FEED.format(items="".join(items))


async def run(config, clock, xml, **params):
    config.sources["gdacs_hazards"] = SourceCfg(params=params)
    r = Relay(config, client=make_client(data={"www.gdacs.org": xml}), now=clock)
    await r.refresh("gdacs_hazards")
    return r.envelope("gdacs_hazards")


@pytest.mark.asyncio
async def test_green_events_elsewhere_are_counted_not_listed(config, clock):
    env = await run(config, clock, feed(item(1), item(2, kind="WF")))
    assert env["status"] == "nominal" and env["data"]["events"] == []
    assert env["summary"] == "No orange or red alerts · 2 green events elsewhere"


@pytest.mark.asyncio
async def test_a_fast_onset_orange_alert_is_active_but_an_orange_drought_is_not(config, clock):
    env = await run(config, clock, feed(item(1, kind="TC", level="Orange", country="Philippines", iso="PHL"), item(2, kind="DR", level="Orange", country="Mexico", iso="MEX")))
    assert env["status"] == "active" and env["summary"] == "Orange cyclone, Philippines"
    assert [e["active"] for e in env["data"]["events"]] == [True, False]
    env = await run(config, clock, feed(item(2, kind="DR", level="Orange"), item(3, level="Orange", country="China", iso="CHN")))
    assert env["status"] == "nominal" and env["summary"] == "2 orange alerts, none urgent"  # orange earthquakes and droughts are listed, not urgent
    assert env["data"]["events"][0]["severity"] == "Magnitude 5.1M"


@pytest.mark.asyncio
async def test_red_is_always_active_and_watched_countries_show_at_any_level(config, clock):
    env = await run(config, clock, feed(item(1, kind="WF", level="Red")))
    assert env["status"] == "active"
    env = await run(config, clock, feed(item(1, country="Kenya", iso="KEN")), watch_countries=["ken"])
    ev = env["data"]["events"]
    assert env["status"] == "nominal" and ev[0]["country"] == "Kenya" and ev[0]["relevant"] and env["data"]["quiet"] == 0
    env = await run(config, clock, feed(item(1, country="Kenya", iso="KEN", level="Orange", kind="DR")), watch_countries=["KEN"])
    assert env["status"] == "active"  # an orange alert in a watched country counts whatever its type


@pytest.mark.asyncio
async def test_events_near_home_are_listed_with_their_distance(config, clock):
    env = await run(config, clock, feed(item(1, country="USA", iso="USA", lat=39.5, lon=-94.5), item(2, lat=-18, lon=178)))
    assert [e["country"] for e in env["data"]["events"]] == ["USA"] and env["data"]["events"][0]["distance_km"] < 100


@pytest.mark.asyncio
async def test_ended_and_old_events_are_dropped(config, clock):
    xml = feed(item(1, level="Orange", current="false"), item(2, level="Orange", mod="Mon, 05 Oct 2026 07:25:32 GMT"))
    env = await run(config, clock, xml)
    assert env["data"]["events"] == [] and env["status"] == "nominal"


@pytest.mark.asyncio
async def test_an_unreadable_feed_is_unknown(config, clock):
    env = await run(config, clock, "<html>blocked")
    assert env["status"] == "unknown" and env["fetch"]["error"] == "unexpected response format"
