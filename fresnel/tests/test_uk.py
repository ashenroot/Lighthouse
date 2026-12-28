"""The Great Britain sources, and running a relay that is not in the US."""
import httpx
import pytest

from conftest import NOW, make_client
from fresnel.config import Config, SourceCfg
from fresnel.relay import Relay

RSS = """<?xml version="1.0" encoding="UTF-8"?><rss version="2.0"><channel><title>Met Office warnings for UK</title>{items}</channel></rss>"""
ITEM = "<item><title>{t}</title><link>https://www.metoffice.gov.uk/weather/warnings-and-advice/{n}</link><pubDate>Sat, 26 Dec 2026 14:00:31 GMT</pubDate></item>"


def met(*titles):
    return RSS.format(items="".join(ITEM.format(t=t, n=i) for i, t in enumerate(titles)))


def flood(fid, level, county="Greater London", area="Thames", msg="Flooding is possible."):
    return {"description": f"River {fid}", "eaAreaName": area, "floodAreaID": fid, "severityLevel": level,
            "severity": "x", "message": msg, "timeMessageChanged": "2026-12-27T09:07:00", "floodArea": {"county": county}}


def threat_body(national="severe", ni="substantial"):
    html = (f"<h2>National threat level</h2><p>The threat to the UK (England, Wales, Scotland and Northern Ireland) from terrorism is {national}.</p>"
            f"<h2>Northern Ireland-related threat level</h2><p>The threat to Northern Ireland from Northern Ireland-related terrorism is {ni}.</p>")
    return {"updated_at": "2026-11-13T15:02:41+00:00", "details": {"parts": [{"slug": "terrorism-threat-levels", "body": html}, {"slug": "other", "body": "x"}]}}


def tfl_line(name, code, desc, reason=None):
    return {"name": name, "modeName": "tube", "lineStatuses": [{"statusSeverity": code, "statusSeverityDescription": desc, **({"reason": reason} if reason else {})}]}


def road(rid, level, closure=False, category="Works"):
    return {"id": rid, "location": f"[A{rid}] Road", "severity": level, "category": category, "hasClosures": closure, "comments": "c"}


def tfl(request):
    path = request.url.path
    if path.endswith("/Status"):
        return [tfl_line("Central", 10, "Good Service"), tfl_line("Northern", 2, "Suspended", "Signal failure at Camden Town."),
                tfl_line("District", 5, "Part Closure", "Engineering works."), tfl_line("Jubilee", 6, "Severe Delays")]
    if path.endswith("/Disruption"):
        return [road(1, "Minimal"), road(2, "Moderate", closure=True), road(3, "Moderate"), road(4, "Serious", category="Collisions")]
    return [{"displayName": "A40", "statusSeverity": "Good"}, {"displayName": "A406 North Circular", "statusSeverity": "Serious"}]


def travel(country, changed, alert=(), change="Updated entry requirements."):
    return {"title": f"{country} travel advice", "public_updated_at": f"{changed}T10:00:00+00:00",
            "details": {"alert_status": list(alert), "change_description": change, "country": {"name": country}}}


def gov_uk(request):
    path = request.url.path
    if "/foreign-travel-advice/" in path:
        slug = path.rsplit("/", 1)[-1]
        if slug not in ("kenya", "usa"):
            return httpx.Response(404, json={"error": "not found"})
        return travel("Kenya", "2026-10-13", ["avoid_all_travel_to_parts"]) if slug == "kenya" else travel("USA", "2026-08-01")
    return threat_body()


def uk_feeds(**over):
    syswarn = [
        {"warningType": "SO-SO TRADES", "publishTime": "2026-10-14T11:00:00Z", "warningText": "routine"},
        {"warningType": "ELECTRICITY MARGIN NOTICE", "publishTime": "2026-10-14T08:00:00Z", "warningText": "Margin is tight\\ntonight."},
        {"warningType": "IT SYSTEMS OUTAGE", "publishTime": "2026-10-10T08:00:00Z", "warningText": "A web page is down."},
    ]

    def ukhsa(request):
        rate = {"Influenza": 12.6, "RSV": 5.2, "COVID-19": 5.65}[next(t for t in ("Influenza", "RSV", "COVID-19") if f"/topics/{t}/" in request.url.path)]
        daily = "positivity" in request.url.path
        rows = [{"date": f"2026-{(i // 28) + 7:02d}-{(i % 28) + 1:02d}" if daily else f"2026-{(i // 4) + 7:02d}-{(i % 4) * 7 + 1:02d}",
                 "metric_value": rate - (len(range(70)) - i) * 0.01, "in_reporting_delay_period": False} for i in range(70 if daily else 12)]
        rows[-1]["metric_value"], rows[-1]["in_reporting_delay_period"] = rate, True
        return {"count": len(rows), "results": rows}

    data = {
        "www.metoffice.gov.uk": met("Amber warning of Wind affecting Wales", "Yellow warning of Rain affecting London &amp; South East England"),
        "environment.data.gov.uk": {"items": [flood("A", 3), flood("B", 2, county="Cumbria", area="Cumbria and Lancashire"), flood("C", 4)]},
        "data.elexon.co.uk": {"data": syswarn},
        "/intensity": {"data": [{"intensity": {"forecast": 59, "actual": 65, "index": "low"}}]},
        "/generation": {"data": {"generationmix": [{"fuel": "wind", "perc": 65.6}, {"fuel": "gas", "perc": 15.6}]}},
        "www.gov.uk": gov_uk,
        "api.tfl.gov.uk": tfl,
        "api.ukhsa-dashboard.data.gov.uk": ukhsa,
        "data.food.gov.uk": {"items": [
            {"title": "Pladis recalls snacks", "shortTitle": "Pladis recalls snacks", "modified": "2026-10-13T09:00:00Z", "alertURL": "https://food.gov.uk/a", "type": ["x/def/AA", "x/def/Alert"]},
            {"title": "Ancient", "modified": "2018-01-29T16:25:08+00:00", "alertURL": "https://food.gov.uk/b", "type": ["x/def/PRIN"]}]},
    }
    data.update(over)
    return data


@pytest.fixture
def uk_config(tmp_path):
    return Config.model_validate({
        "location": {"name": "London", "lat": 51.5, "lon": -0.1, "country": "GB"},
        "server": {"data_dir": str(tmp_path / "data")},
        "only_listed_sources": True,
        "visitors": {"enabled": False},
        "sources": {sid: {} for sid in ("met_office_warnings", "ea_floods", "uk_grid", "uk_threat_level", "ukhsa_respiratory", "fsa_alerts", "tfl_status")},
    })


_runs = iter(range(1000))


async def fetch(config, clock, sid, **data):
    config.server.data_dir = f"{config.server.data_dir.split('/run')[0]}/run{next(_runs)}"  # each call starts with no last-good copy of anything
    r = Relay(config, client=make_client(data=uk_feeds(**data)), now=clock)
    await r.refresh(sid)
    return r.envelope(sid)


@pytest.mark.asyncio
async def test_a_relay_outside_the_us_runs_only_the_sources_it_lists(uk_config, clock):
    r = Relay(uk_config, client=make_client(data=uk_feeds()), now=clock)
    assert set(r.sources) == {"met_office_warnings", "ea_floods", "uk_grid", "uk_threat_level", "ukhsa_respiratory", "fsa_alerts", "tfl_status"}
    snap = r.snapshot()
    assert snap["zip_lookup"] is False and snap["location"]["country"] == "GB" and snap["location"]["state"] is None


@pytest.mark.asyncio
async def test_country_feeds_stay_off_in_a_us_install_until_listed(config, clock):
    r = Relay(config, client=make_client(), now=clock)
    assert "met_office_warnings" not in r.sources and "nws_alerts" in r.sources
    config.sources["uk_threat_level"] = SourceCfg()
    assert "uk_threat_level" in Relay(config, client=make_client(), now=clock).sources


@pytest.mark.asyncio
async def test_met_office_warnings_rank_by_colour_and_go_active_at_amber(uk_config, clock):
    env = await fetch(uk_config, clock, "met_office_warnings")
    assert env["status"] == "active" and env["summary"] == "2 weather warnings: 1 amber, 1 yellow"
    assert [w["colour"] for w in env["data"]["warnings"]] == ["amber", "yellow"]
    env = await fetch(uk_config, clock, "met_office_warnings", **{"www.metoffice.gov.uk": met("Yellow warning of Rain affecting Wales")})
    assert env["status"] == "nominal"
    env = await fetch(uk_config, clock, "met_office_warnings", **{"www.metoffice.gov.uk": met()})
    assert env["status"] == "nominal" and env["summary"] == "No weather warnings in force"
    env = await fetch(uk_config, clock, "met_office_warnings", **{"www.metoffice.gov.uk": met("Severe weather")})
    assert env["status"] == "active"  # a warning whose colour is not stated is not played down


@pytest.mark.asyncio
async def test_met_office_unknown_region_and_bad_answers_fail_visibly(uk_config, clock):
    uk_config.sources["met_office_warnings"] = SourceCfg(params={"regions": ["zz"]})
    env = await fetch(uk_config, clock, "met_office_warnings", **{"www.metoffice.gov.uk": httpx.Response(404, text="no")})
    assert env["status"] == "unknown" and "no warnings feed for region 'zz'" in env["fetch"]["error"]
    uk_config.sources["met_office_warnings"] = SourceCfg()
    env = await fetch(uk_config, clock, "met_office_warnings", **{"www.metoffice.gov.uk": "<!DOCTYPE x><rss/>"})
    assert env["fetch"]["error"] == "unexpected response format"


@pytest.mark.asyncio
async def test_floods_count_levels_filter_by_county_and_ignore_lifted_warnings(uk_config, clock):
    env = await fetch(uk_config, clock, "ea_floods")
    assert env["status"] == "active" and env["summary"] == "1 flood warning, 1 flood alert"
    assert [i["id"] for i in env["data"]["items"]] == ["B", "A"] and env["data"]["items"][0]["url"].endswith("/target-area/B")
    uk_config.sources["ea_floods"] = SourceCfg(params={"counties": ["london"]})
    env = await fetch(uk_config, clock, "ea_floods")
    assert env["status"] == "nominal" and env["data"]["total"] == 1
    env = await fetch(uk_config, clock, "ea_floods", **{"environment.data.gov.uk": {"items": []}})
    assert env["summary"] == "No flood warnings or alerts"


@pytest.mark.asyncio
async def test_grid_ignores_routine_notices_and_flags_a_margin_notice(uk_config, clock):
    env = await fetch(uk_config, clock, "uk_grid")
    assert env["status"] == "active" and env["summary"] == "Carbon intensity 65 gCO2/kWh (low); 1 serious system warning"
    assert [w["type"] for w in env["data"]["warnings"]] == ["Electricity Margin Notice", "It Systems Outage"]
    assert env["data"]["generation"][0] == {"fuel": "wind", "pct": 65.6}
    old = {"data": [{"warningType": "ELECTRICITY MARGIN NOTICE", "publishTime": "2026-10-13T08:00:00Z", "warningText": "old"}]}
    env = await fetch(uk_config, clock, "uk_grid", **{"data.elexon.co.uk": old})
    assert env["status"] == "nominal" and env["summary"].endswith("no serious system warnings")  # older than active_hours


@pytest.mark.asyncio
async def test_threat_level_is_read_from_the_page_text(uk_config, clock):
    env = await fetch(uk_config, clock, "uk_threat_level")
    assert env["status"] == "nominal" and env["summary"] == "National threat level SEVERE: an attack is highly likely"
    assert env["data"]["northern_ireland"] == "substantial"
    uk_config.sources["uk_threat_level"] = SourceCfg(params={"active_level": "severe"})
    assert (await fetch(uk_config, clock, "uk_threat_level"))["status"] == "active"
    env = await fetch(uk_config, clock, "uk_threat_level", **{"www.gov.uk": {"details": {"parts": [{"slug": "terrorism-threat-levels", "body": "<p>Moved.</p>"}]}}})
    assert env["status"] == "unknown" and env["fetch"]["error"] == "could not read the threat level from GOV.UK"


@pytest.mark.asyncio
async def test_respiratory_illness_goes_active_above_its_level_and_flags_revisable_data(uk_config, clock):
    env = await fetch(uk_config, clock, "ukhsa_respiratory")
    flu, rsv, covid = env["data"]["illnesses"]
    assert env["status"] == "active" and flu["active"] and not rsv["active"] and not covid["active"]
    assert flu["value"] == 12.6 and len(flu["trend"]) == 8 and len(covid["trend"]) == 8 and flu["revisable"]
    assert env["summary"].endswith("high: Influenza")
    uk_config.sources["ukhsa_respiratory"] = SourceCfg(params={"active_at": {"Influenza": 50}})
    assert (await fetch(uk_config, clock, "ukhsa_respiratory"))["status"] == "nominal"


@pytest.mark.asyncio
async def test_food_alerts_inside_the_window_and_action_alerts_are_active(uk_config, clock):
    env = await fetch(uk_config, clock, "fsa_alerts")
    assert env["status"] == "nominal" and env["data"]["total"] == 1 and env["data"]["alerts"][0]["kind_label"] == "Allergy alert"
    uk_config.sources["fsa_alerts"] = SourceCfg(params={"active_kinds": ["AA"]})
    assert (await fetch(uk_config, clock, "fsa_alerts"))["status"] == "active"
    uk_config.sources["fsa_alerts"] = SourceCfg(params={"active_kinds": ["AA"], "active_days": 0})
    assert (await fetch(uk_config, clock, "fsa_alerts"))["status"] == "nominal"  # issued yesterday, so outside a window of zero days


@pytest.mark.asyncio
async def test_london_transport_counts_only_real_disruption_not_planned_works(uk_config, clock):
    env = await fetch(uk_config, clock, "tfl_status")
    d = env["data"]
    assert env["status"] == "active" and env["summary"] == "2 of 4 lines disrupted; 2 serious road disruptions"
    assert [l["name"] for l in d["trouble"]] == ["Northern", "Jubilee"] and d["trouble"][0]["reason"].startswith("Signal failure")
    assert [(r["id"], r["closure"]) for r in d["roads"]] == [(4, False), (2, True)]  # serious first; a moderate disruption with a closure is listed; plain moderate works are not
    assert d["corridors"] == [{"road": "A406 North Circular", "status": "Serious"}]


@pytest.mark.asyncio
async def test_london_transport_quiet_day_and_roads_switch(uk_config, clock):
    quiet = lambda request: ([tfl_line("Central", 10, "Good Service"), tfl_line("District", 5, "Part Closure")] if request.url.path.endswith("/Status") else [])
    env = await fetch(uk_config, clock, "tfl_status", **{"api.tfl.gov.uk": quiet})
    assert env["status"] == "nominal" and env["summary"] == "Good service on 2 lines; no serious road disruption"
    uk_config.sources["tfl_status"] = SourceCfg(params={"roads": False})
    env = await fetch(uk_config, clock, "tfl_status")
    assert env["summary"] == "2 of 4 lines disrupted" and env["data"]["roads"] == []


@pytest.mark.asyncio
async def test_travel_advice_flags_a_recent_change_and_a_countrywide_warning(uk_config, clock):
    uk_config.sources["fcdo_travel_advice"] = SourceCfg(params={"countries": ["kenya", "usa"]})
    env = await fetch(uk_config, clock, "fcdo_travel_advice")
    kenya, usa = env["data"]["countries"]
    assert env["status"] == "active" and env["summary"] == "Kenya: advice updated"
    assert kenya["recent"] and kenya["warnings"] == ["Advises against all travel to parts"] and not kenya["countrywide"] and not usa["recent"]
    uk_config.sources["fcdo_travel_advice"] = SourceCfg(params={"countries": ["usa"]})
    env = await fetch(uk_config, clock, "fcdo_travel_advice")
    assert env["status"] == "nominal" and env["summary"] == "No recent changes for 1 country"
    gov = {"www.gov.uk": lambda r: travel("USA", "2026-08-01", ["avoid_all_but_essential_travel"])}
    env = await fetch(uk_config, clock, "fcdo_travel_advice", **gov)
    assert env["status"] == "active" and env["summary"] == "USA: advises against all but essential travel"


@pytest.mark.asyncio
async def test_travel_advice_for_an_unknown_country_fails_visibly(uk_config, clock):
    uk_config.sources["fcdo_travel_advice"] = SourceCfg(params={"countries": ["kenya", "atlantis"]})
    env = await fetch(uk_config, clock, "fcdo_travel_advice")
    assert env["status"] == "unknown" and env["fetch"]["error"] == "no FCDO travel advice named atlantis"
