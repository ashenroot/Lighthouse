"""The Norway sources: MET Norway warnings and forecast, NVE Varsom."""
from datetime import timedelta

import pytest

from conftest import make_client
from fresnel.config import Config
from fresnel.relay import Relay


def alert(aid, level, event="snow", county=(), domain="land", area="Troms", status="Actual"):
    return {"type": "Feature", "when": {"interval": ["2026-12-31T09:00:00+00:00", "2027-01-01T01:00:00+00:00"]},
            "properties": {"id": aid, "awareness_level": level, "eventAwarenessName": event.title(), "event": event, "county": list(county),
                           "geographicDomain": domain, "area": area, "status": status, "description": "Heavy  snow\nexpected.", "instruction": "Drive carefully.",
                           "eventEndingTime": "2027-01-01T01:00:00+00:00", "web": "\n  https://www.met.no/x\n"}}


def metalerts(*features):
    return {"lang": "en", "type": "FeatureCollection", "features": list(features)}


def timeseries(n=60):
    rows = []
    for i in range(n):
        h = (12 + i) % 24
        day = 29 + (12 + i) // 24
        t = f"2026-12-{day:02d}T{h:02d}:00:00Z" if day <= 31 else f"2027-01-{day - 31:02d}T{h:02d}:00:00Z"
        rows.append({"time": t, "data": {"instant": {"details": {"air_temperature": -4.0 + (i % 12) * 0.5, "wind_speed": 3.0 + (i % 5), "wind_from_direction": 200.0}},
                                       "next_1_hours": {"summary": {"symbol_code": "lightsnow_day"}, "details": {"precipitation_amount": 0.2}}}})
    return {"type": "Feature", "properties": {"meta": {"updated_at": "2026-12-29T11:35:14Z"}, "timeseries": rows}}


def avalanche(levels):
    from conftest import NOW
    today, tomorrow = NOW.date().isoformat(), (NOW.date() + timedelta(days=1)).isoformat()
    return [{"Id": rid, "Name": name, "TypeId": 20, "AvalancheWarningList": [
        {"RegionId": rid, "ValidFrom": f"{today}T00:00:00", "DangerLevel": str(a)}, {"RegionId": rid, "ValidFrom": f"{tomorrow}T00:00:00", "DangerLevel": str(b)}]}
        for rid, name, a, b in levels]


def county_rows(levels):
    return [{"ActivityLevel": str(lv), "MunicipalityCsvString": code, "MunicipalityList": [{"Id": code, "Name": name}],
             "ValidFrom": "2026-12-29T07:00:00", "ValidTo": "2026-12-30T06:59:59"} for code, name, lv in levels]


def feeds(alerts=None, flood=None, slide=None, av=None):
    alerts = alerts if alerts is not None else metalerts(
        alert("a1", "3; orange; Severe", "gale", county=["55"], area="Troms"),
        alert("a2", "2; yellow; Moderate", "snow", county=["56"], area="Finnmark"),
        alert("a3", "4; red; Extreme", "rain", county=["46"], area="Vestland"),
        alert("a4", "3; orange; Severe", "icing", domain="marine", area="Vestfjorden"),
        alert("a5", "3; orange; Severe", "test", county=["55"], status="Test"))
    av = av if av is not None else avalanche([(3011, "Tromsø", 2, 3), (3010, "Lyngen", 2, 2), (3009, "Nord-Troms", 0, 0)])
    flood = flood if flood is not None else county_rows([("5501", "Tromsø", 1), ("5546", "Kåfjord", 2)])
    slide = slide if slide is not None else county_rows([("5501", "Tromsø", 1)])

    def met(request):
        return alerts if "metalerts" in request.url.path else timeseries()

    def nve(request):
        path = request.url.path
        return av if "/avalanche/" in path else flood if "/flood/" in path else slide

    return {"api.met.no": met, "api01.nve.no": nve}


def config(tmp_path, **sources):
    return Config.model_validate({
        "location": {"name": "Tromsø", "lat": 69.65, "lon": 18.96, "country": "NO"},
        "server": {"data_dir": str(tmp_path / "data")}, "only_listed_sources": True, "visitors": {"enabled": False},
        "sources": sources})


_runs = iter(range(1000))


async def run(tmp_path, clock, sid, params=None, **kw):
    cfg = config(tmp_path / f"run{next(_runs)}", **{sid: {"params": params or {}}})  # each call starts with no last-good copy
    r = Relay(cfg, client=make_client(data=feeds(**kw)), now=clock)
    await r.refresh(sid)
    return r.envelope(sid)


@pytest.mark.asyncio
async def test_warnings_keep_the_chosen_counties_and_go_active_at_orange(tmp_path, clock):
    env = await run(tmp_path, clock, "met_no_warnings", {"counties": ["55", "56"]})
    d = env["data"]
    assert [(w["event"], w["colour"]) for w in d["warnings"]] == [("Gale", "orange"), ("Snow", "yellow")]  # red in Vestland, the marine one and the test one are left out
    assert env["status"] == "active" and env["summary"] == "2 weather warnings: 1 orange, 1 yellow"
    assert d["warnings"][0]["url"] == "https://www.met.no/x" and d["warnings"][0]["text"] == "Heavy snow expected."


@pytest.mark.asyncio
async def test_sea_warnings_come_only_for_named_areas_and_yellow_alone_is_quiet(tmp_path, clock):
    env = await run(tmp_path, clock, "met_no_warnings", {"counties": ["56"], "marine_areas": ["vestfjord"]})
    assert [w["marine"] for w in env["data"]["warnings"]] == [True, False] and env["status"] == "active"
    env = await run(tmp_path, clock, "met_no_warnings", {"counties": ["56"]})
    assert env["status"] == "nominal" and [w["colour"] for w in env["data"]["warnings"]] == ["yellow"]
    env = await run(tmp_path, clock, "met_no_warnings", {"counties": ["55"]}, alerts=metalerts())
    assert env["status"] == "nominal" and env["summary"] == "No weather warnings in force"


@pytest.mark.asyncio
async def test_warnings_fail_visibly_on_a_wrong_shape(tmp_path, clock):
    env = await run(tmp_path, clock, "met_no_warnings", {"counties": ["55"]}, alerts={"error": "nope"})
    assert env["status"] == "unknown" and env["fetch"]["error"] == "unexpected response format"


@pytest.mark.asyncio
async def test_forecast_for_the_owners_place(tmp_path, clock):
    env = await run(tmp_path, clock, "met_no_forecast")
    d = env["data"]
    assert env["status"] == "nominal" and d["now"]["symbol"] == "lightsnow" and d["now"]["wind_dir"] == 200
    assert d["next_24h"]["min"] <= d["next_24h"]["max"] and d["following_24h"] is not None
    assert env["summary"].startswith("-4°C, wind 3 m/s; next 24 h")


@pytest.mark.asyncio
async def test_varsom_reports_danger_and_goes_active_at_considerable(tmp_path, clock):
    env = await run(tmp_path, clock, "nve_varsom", {"avalanche_regions": [3011, 3010, 3009], "counties": ["55"]})
    d = env["data"]
    assert [(a["region"], a["today"], a["tomorrow"]) for a in d["avalanche"]] == [("Tromsø", 2, 3), ("Lyngen", 2, 2), ("Nord-Troms", 0, 0)]
    assert env["status"] == "active" and "considerable" in env["summary"]
    assert [(w["municipality"], w["name"]) for w in d["flood"]] == [("Kåfjord", "Yellow")] and d["landslide"] == []


@pytest.mark.asyncio
async def test_varsom_is_quiet_when_nothing_is_high_and_names_a_bad_region(tmp_path, clock):
    quiet = avalanche([(3011, "Tromsø", 2, 2)])
    env = await run(tmp_path, clock, "nve_varsom", {"avalanche_regions": [3011], "counties": ["55"]}, av=quiet, flood=county_rows([("5501", "Tromsø", 1)]))
    assert env["status"] == "nominal" and env["summary"] == "avalanche danger up to moderate; no flood or landslide warnings"
    env = await run(tmp_path, clock, "nve_varsom", {"avalanche_regions": [9999]}, av=quiet)
    assert env["status"] == "unknown" and "no avalanche region 9999" in env["fetch"]["error"]
    orange = county_rows([("5546", "Kåfjord", 3)])
    env = await run(tmp_path, clock, "nve_varsom", {"avalanche_regions": [3011], "counties": ["55"]}, av=quiet, flood=orange)
    assert env["status"] == "active"


def test_an_unquoted_no_in_yaml_still_means_norway():
    import yaml
    c = Config.model_validate(yaml.safe_load("location: {name: Tromsø, country: NO, lat: 69.65, lon: 18.96}\nboard: {name: Fyr}"))
    assert c.location.country == "NO" and c.board.name == "Fyr" and c.board.tagline.startswith("Watch the sky")


@pytest.mark.asyncio
async def test_the_snapshot_carries_the_boards_name(tmp_path, clock):
    cfg = config(tmp_path, met_no_forecast={})
    cfg.board.name, cfg.board.tagline = "Fyr", "Følg med på himmelen. Pass på kysten."
    snap = Relay(cfg, client=make_client(data=feeds()), now=clock).snapshot()
    assert snap["board"] == {"name": "Fyr", "tagline": "Følg med på himmelen. Pass på kysten.", "brief_title": "Keeper's Log"}


def test_the_example_config_validates_and_names_only_known_sources():
    import yaml
    from pathlib import Path
    from fresnel.sources import REGISTRY
    c = Config.model_validate(yaml.safe_load((Path(__file__).parents[1] / "config.no.example.yaml").read_text(encoding="utf-8")))
    assert c.location.country == "NO" and set(c.sources) <= set(REGISTRY) and {"met_no_warnings", "nve_varsom", "mil_air"} <= set(c.sources)
    assert c.board.name == "Fyr" and c.board.brief_title == "Keeper's Log"  # the board stays in English


AVINOR = """<?xml version="1.0" encoding="ISO-8859-1"?>
<airport name="TOS"><flights lastUpdate="2026-12-29T11:00:00Z">
{rows}</flights></airport>"""


def flight(fid, status, new=None, sched="2026-12-29T12:00:00Z", dir="D", other="OSL"):
    t = f' time="{new}"' if new else ""
    return (f"<flight uniqueID='1'><airline>X</airline><flight_id>{fid}</flight_id><dom_int>D</dom_int><schedule_time>{sched}</schedule_time>"
            f"<arr_dep>{dir}</arr_dep><airport>{other}</airport><status code=\"{status}\"{t}/></flight>\n")


def avinor(*rows):
    return AVINOR.format(rows="".join(rows)).encode("iso-8859-1")


async def run_feed(tmp_path, clock, sid, params, hosts):
    cfg = config(tmp_path / f"run{next(_runs)}", **{sid: {"params": params}})
    import httpx
    wrap = {h: (httpx.Response(200, content=v) if isinstance(v, bytes) else v) for h, v in hosts.items()}
    wrap = {h: (lambda req, v=v: v(req) if callable(v) and not isinstance(v, httpx.Response) else v) for h, v in wrap.items()}
    r = Relay(cfg, client=make_client(data=wrap), now=clock)
    await r.refresh(sid)
    return r.envelope(sid)


@pytest.mark.asyncio
async def test_avinor_lists_cancellations_and_long_delays_only(tmp_path, clock):
    body = avinor(flight("WF1", "C"), flight("WF2", "E", "2026-12-29T13:30:00Z"), flight("WF3", "E", "2026-12-29T12:10:00Z"), flight("SK4", "D", "2026-12-29T12:00:00Z"))
    env = await run_feed(tmp_path, clock, "avinor_flights", {"airports": ["tos"]}, {"asrv.avinor.no": body})
    d = env["data"]["airports"][0]
    assert d["flights"] == 4 and [f["flight"] for f in d["cancelled"]] == ["WF1"] and [(f["flight"], f["minutes"]) for f in d["delayed"]] == [("WF2", 90)]
    assert env["status"] == "nominal" and env["summary"] == "1 cancelled, 1 delayed over 60 min at TOS"


@pytest.mark.asyncio
async def test_avinor_goes_active_at_four_cancellations_and_rejects_bad_input(tmp_path, clock):
    body = avinor(*[flight(f"WF{i}", "C") for i in range(4)])
    env = await run_feed(tmp_path, clock, "avinor_flights", {"airports": ["TOS"]}, {"asrv.avinor.no": body})
    assert env["status"] == "active"
    env = await run_feed(tmp_path, clock, "avinor_flights", {"airports": ["TOS"]}, {"asrv.avinor.no": b"<html>nope</html>"})
    assert env["status"] == "unknown" and "unexpected response" in env["fetch"]["error"]
    env = await run_feed(tmp_path, clock, "avinor_flights", {"airports": ["TROMSO"]}, {"asrv.avinor.no": body})
    assert env["status"] == "unknown"


def httpx_ok(b):
    import httpx
    return httpx.Response(200, content=b)


def sx(*items):
    return ('<Siri xmlns="http://www.siri.org.uk/siri"><ServiceDelivery><SituationExchangeDelivery><Situations>'
            + "".join(items) + "</Situations></SituationExchangeDelivery></ServiceDelivery></Siri>").encode()


def notice(num, sev, start="2026-09-01T00:00:00+02:00", end=None, progress="open", summary="Innstilt.", text="Grunnet vær."):
    e = f"<EndTime>{end}</EndTime>" if end else ""
    return (f"<PtSituationElement><SituationNumber>{num}</SituationNumber><Progress>{progress}</Progress><Severity>{sev}</Severity>"
            f"<ValidityPeriod><StartTime>{start}</StartTime>{e}</ValidityPeriod><Summary>{summary}</Summary><Description>{text}</Description></PtSituationElement>")


@pytest.mark.asyncio
async def test_entur_keeps_current_notices_and_flags_severe_ones(tmp_path, clock):
    body = sx(notice("A", "verySevere"), notice("B", "normal"), notice("C", "severe", end="2026-09-01T00:00:00+02:00"),
              notice("D", "severe", start="2027-02-01T00:00:00+01:00"), notice("E", "severe", progress="closed"))
    env = await run_feed(tmp_path, clock, "entur_disruptions", {"datasets": ["TRO"]}, {"api.entur.io": body})
    assert [n["id"] for n in env["data"]["notices"]] == ["A", "B"] and env["status"] == "active"
    assert env["summary"] == "2 notices, 1 severe" and env["data"]["notices"][0]["summary"] == "Innstilt."


@pytest.mark.asyncio
async def test_entur_quiet_and_sends_client_name(tmp_path, clock):
    seen = []

    def feed(request):
        seen.append(request.headers.get("ET-Client-Name"))
        return httpx_ok(sx())

    env = await run_feed(tmp_path, clock, "entur_disruptions", {"datasets": ["TRO"]}, {"api.entur.io": feed})
    assert env["status"] == "nominal" and env["summary"] == "No disruption notices in force" and seen == ["ashenroot-lighthouse"]
    env = await run_feed(tmp_path, clock, "entur_disruptions", {"datasets": ["TRO"]}, {"api.entur.io": b"<html/>"})
    assert env["status"] == "unknown"


def arc(*rows):
    return {"features": [{"attributes": r} for r in rows]}


def outage(eid, muni, area, cust=0, start=1_790_000_000_000, end=1_899_000_000_000):
    return {"EVENTID": eid, "STATE_TXT": "Pågående", "TYPE_TXT": "Driftsforstyrrelse", "STARTTIME": start, "TIMELIMIT": end, "MUNICIPAL_TXT": muni,
            "PURCHAREA_TXT": area, "NUM_AB": cust, "CUSTOMER_WEB_TEXT": "Strømbruddet er  kjent."}


def arva(current, planned):
    return lambda req: arc(*current) if "Stromstans" in req.url.path else arc(*planned)


@pytest.mark.asyncio
async def test_arva_filters_by_municipality_or_area_and_goes_active_on_customers(tmp_path, clock):
    cur = [outage(1, "TROMSØ", "TROMS", 150), outage(2, "BODØ", "NORDLAND", 900), outage(3, "LYNGEN", None, 5)]
    plan = [outage(4, "TROMSØ", None), outage(5, "SENJA", "TROMS"), outage(6, "BODØ", "NORDLAND"), outage(7, "TROMSØ", None, end=1_000)]
    p = {"municipalities": ["tromsø", "Lyngen"], "areas": ["TROMS"], "links": [{"name": "Vissi", "url": "https://www.vissi.no/strombrudd/"}, {"name": "bad", "url": "javascript:x"}]}
    env = await run_feed(tmp_path, clock, "arva_outages", p, {"arcgis.tromskraft.no": arva(cur, plan)})
    d = env["data"]
    assert [o["id"] for o in d["current"]] == [1, 3] and d["current"][0]["text"] == "Strømbruddet er kjent."
    assert [x["id"] for x in d["planned"]] == [4, 5] and [l["name"] for l in d["links"]] == ["Vissi"]  # the ended one and Bodø are dropped
    assert env["status"] == "active" and env["summary"] == "2 outages, 155 customers"


@pytest.mark.asyncio
async def test_arva_quiet_and_failure_is_unknown_not_clear(tmp_path, clock):
    env = await run_feed(tmp_path, clock, "arva_outages", {"municipalities": ["TROMSØ"]}, {"arcgis.tromskraft.no": arva([], [outage(4, "TROMSØ", None)])})
    assert env["status"] == "nominal" and env["summary"] == "No current outages · 1 planned"
    env = await run_feed(tmp_path, clock, "arva_outages", {"municipalities": ["TROMSØ"]}, {"arcgis.tromskraft.no": lambda r: {"error": {"code": 500}}})
    assert env["status"] == "unknown"


def fhi_feed(weeks, rates, tests=1000, swap=False):
    """A mock of FHI's open API: the query template and a JSON-stat answer. `swap` flips the dimension order the data comes back in."""
    mids = ["Detections", "Tests", "pos_rate"]

    def handler(request):
        import httpx
        if request.url.path.endswith("/query"):
            return httpx.Response(200, json={"dimensions": [
                {"code": "dateusedforstatistics", "filter": "item", "values": ["2026-w01"] + weeks}, {"code": "aldersgruppe", "filter": "item", "values": ["Alle", "0-4 år"]},
                *([{"code": "influenzatypeandsubtype", "filter": "item", "values": ["A+B", "A"]}] if "/724/" in request.url.path else []),
                *([{"code": "rsvtype", "filter": "item", "values": ["A+B", "A"]}] if "/729/" in request.url.path else []), {"code": "surveillancetype", "filter": "item", "values": ["NONSTL", "STL"]}, {"code": "MEASURE_TYPE", "filter": "item", "values": mids}]})
        body = request.read().decode()
        assert "NONSTL" in body and '"Alle"' in body and "2026-w01" not in body
        ids = ["MEASURE_TYPE", "dateusedforstatistics"] if swap else ["dateusedforstatistics", "MEASURE_TYPE"]
        cats = {"dateusedforstatistics": weeks, "MEASURE_TYPE": mids}
        value = []
        for a in (cats[ids[0]]):
            for b in (cats[ids[1]]):
                wk, m = (b, a) if swap else (a, b)
                value.append({"Detections": 50, "Tests": tests, "pos_rate": rates[weeks.index(wk)]}[m])
        dims = {k: {"category": {"index": cats.get(k) or ["x"], "label": {}}} for k in ids}
        for k in ("aldersgruppe", "surveillancetype", "influenzatypeandsubtype", "rsvtype"):
            if k in body:
                dims[k] = {"category": {"index": {"Alle": 0} if k == "aldersgruppe" else {"NONSTL": 0} if k == "surveillancetype" else {"A+B": 0}}}
        extra = [k for k in dims if k not in ids]
        order = extra + ids
        return httpx.Response(200, json={"id": order, "size": [1] * len(extra) + [len(cats[ids[0]]), len(cats[ids[1]])], "dimension": dims, "value": value})
    return handler


@pytest.mark.asyncio
async def test_fhi_respiratory_reads_the_latest_week_whatever_the_dimension_order(tmp_path, clock):
    weeks = ["2026-w47", "2026-w48", "2026-w49", "2026-w50"]
    for swap in (False, True):
        env = await run_feed(tmp_path, clock, "fhi_respiratory", {"weeks": 4}, {"statistikk-data.fhi.no": fhi_feed(weeks, [4.0, 8.0, 12.5, 11.0], swap=swap)})
        flu = env["data"]["illnesses"][0]
        assert (flu["illness"], flu["week"], flu["value"], flu["previous"], flu["trend"]) == ("Influenza", "2026-w50", 11.0, 12.5, [4.0, 8.0, 12.5, 11.0])
        assert env["status"] == "active" and "Influenza 11%" in env["summary"]  # 11 is over the 10 starting point


@pytest.mark.asyncio
async def test_fhi_respiratory_quiet_and_fails_visibly(tmp_path, clock):
    weeks = ["2026-w49", "2026-w50"]
    env = await run_feed(tmp_path, clock, "fhi_respiratory", {"weeks": 2}, {"statistikk-data.fhi.no": fhi_feed(weeks, [1.0, 2.0])})
    assert env["status"] == "nominal"
    env = await run_feed(tmp_path, clock, "fhi_respiratory", {"weeks": 2}, {"statistikk-data.fhi.no": lambda r: {"oops": 1}})
    assert env["status"] == "unknown"


def ais_hosts(rows, seen=None, login_status=200):
    import httpx

    def login(request):
        if seen is not None:
            seen.append(("login", request.read().decode()))
        return httpx.Response(login_status, json={"access_token": "tok123", "expires_in": 3600})

    def latest(request):
        if seen is not None:
            seen.append(("latest", request.headers.get("authorization"), request.read().decode()))
        return httpx.Response(200, json=rows)

    return {"id.barentswatch.no": login, "live.ais.barentswatch.no": latest}


AIS_PARAMS = {"client_id": "me@example.com:lighthouse-no", "areas": [{"name": "Tromsø", "lat": 69.9, "lon": 19.0, "radius_nm": 40}]}


@pytest.mark.asyncio
async def test_barentswatch_ais_counts_by_kind_and_logs_in_with_the_stored_secret(tmp_path, clock, monkeypatch):
    monkeypatch.setenv("FRESNEL_KEY_BARENTSWATCH", "s3cret!value+x")
    rows = [{"mmsi": 1, "shipType": 70, "speedOverGround": 9.1}, {"mmsi": 2, "shipType": 79, "speedOverGround": 0.1}, {"mmsi": 3, "shipType": 82, "speedOverGround": 6},
            {"mmsi": 4, "shipType": 60, "speedOverGround": 12}, {"mmsi": 5, "shipType": 30, "speedOverGround": 3}, {"mmsi": 6, "shipType": None, "speedOverGround": None}]
    seen = []
    env = await run_feed(tmp_path, clock, "barentswatch_ais", AIS_PARAMS, ais_hosts(rows, seen))
    a = env["data"]["areas"][0]
    assert (a["total"], a["under_way"], a["cargo"], a["tanker"], a["passenger"], a["fishing"], a["other"]) == (6, 4, 2, 1, 1, 1, 1)
    assert env["status"] == "nominal" and env["summary"].startswith("6 vessels in 1 area")
    login, latest = seen
    assert "client_secret=s3cret%21value%2Bx" in login[1] and "scope=ais" in login[1] and "me%40example.com%3Alighthouse-no" in login[1]
    assert latest[1] == "Bearer tok123" and '"modelType":"Simple"' in latest[2].replace(" ", "") and '"since"' in latest[2]


@pytest.mark.asyncio
async def test_barentswatch_ais_needs_its_secret_and_reports_a_refused_login(tmp_path, clock, monkeypatch):
    monkeypatch.delenv("FRESNEL_KEY_BARENTSWATCH", raising=False)
    env = await run_feed(tmp_path, clock, "barentswatch_ais", AIS_PARAMS, ais_hosts([]))
    assert env["status"] == "unknown" and env["needs_key"]["key"] == "barentswatch"
    monkeypatch.setenv("FRESNEL_KEY_BARENTSWATCH", "wrong-secret-1")
    env = await run_feed(tmp_path, clock, "barentswatch_ais", AIS_PARAMS, ais_hosts([], login_status=400))
    assert env["status"] == "unknown" and "rejected the client id or secret" in env["fetch"]["error"]
    bad = {**AIS_PARAMS, "areas": [{"name": "x", "lat": 1, "lon": 1, "radius_nm": 900}]}
    env = await run_feed(tmp_path, clock, "barentswatch_ais", bad, ais_hosts([]))
    assert env["status"] == "unknown"


def test_barentswatch_secret_accepts_punctuation_and_explains_a_bad_paste():
    from fresnel.keys import KeyFormatError, clean
    assert clean("s3cret!value+x/=", "barentswatch") == "s3cret!value+x/="
    for bad, word in (("", "empty"), ("short", "5 characters"), ("two words here", "space")):
        with pytest.raises(KeyFormatError, match=word):
            clean(bad, "barentswatch")
    with pytest.raises(KeyFormatError, match="API key"):
        clean("has a space", "eia")


@pytest.mark.asyncio
async def test_entur_only_matching_narrows_one_national_feed(tmp_path, clock):
    body = sx(notice("A", "normal", summary="Cancelled Bodø–Fauske"), notice("B", "normal", summary="Cancelled Skien–Porsgrunn"),
              notice("C", "normal", summary="Innstilt", text="Narvik stasjon er stengt"))
    p = {"datasets": ["NSB"], "only_matching": {"NSB": ["bodø", "Narvik"]}}
    env = await run_feed(tmp_path, clock, "entur_disruptions", p, {"api.entur.io": body})
    assert [n["id"] for n in env["data"]["notices"]] == ["A", "C"]
    env = await run_feed(tmp_path, clock, "entur_disruptions", {"datasets": ["NSB"]}, {"api.entur.io": body})
    assert len(env["data"]["notices"]) == 3


def freq_body(clock, recent=50.0, older=50.0, age_min=0, n=3600):
    end = clock.t - timedelta(minutes=age_min)
    values = [older] * (n - 300) + [recent] * 300
    return {"StartPointUTC": (end.timestamp() - n) * 1000, "EndPointUTC": end.timestamp() * 1000, "PeriodTickMs": 1000, "Measurements": values}


@pytest.mark.asyncio
async def test_grid_frequency_is_nominal_inside_the_band_and_active_outside_it(tmp_path, clock):
    env = await run_feed(tmp_path, clock, "grid_frequency", {}, {"driftsdata.statnett.no": freq_body(clock, recent=49.95)})
    assert env["status"] == "nominal" and env["data"]["mean"] == 49.95 and env["data"]["min"] == env["data"]["max"] == 49.95
    env = await run_feed(tmp_path, clock, "grid_frequency", {}, {"driftsdata.statnett.no": freq_body(clock, recent=49.85, older=50.0)})
    assert env["status"] == "active" and "outside the normal band" in env["summary"] and env["data"]["mean"] == 49.85


@pytest.mark.asyncio
async def test_grid_frequency_is_unknown_when_stale_empty_or_implausible(tmp_path, clock):
    for body, why in ((freq_body(clock, age_min=30), "minutes old"), ({"EndPointUTC": clock.t.timestamp() * 1000, "Measurements": []}, "no readings"),
                      (freq_body(clock, recent=0.0), "plausible"), ({"nope": 1}, "unexpected response")):
        env = await run_feed(tmp_path, clock, "grid_frequency", {}, {"driftsdata.statnett.no": body})
        assert env["status"] == "unknown" and why in env["fetch"]["error"]


def price_rows(day, prices):
    from datetime import datetime, timezone
    base = datetime.fromisoformat(f"{day}T00:00:00+02:00")
    return [{"NOK_per_kWh": p, "EUR_per_kWh": p / 10.6, "EXR": 10.6, "time_start": (base + timedelta(hours=i)).isoformat(),
             "time_end": (base + timedelta(hours=i + 1)).isoformat()} for i, p in enumerate(prices)]


def price_host(today, tomorrow=None):
    import httpx

    def handler(request):
        path = request.url.path
        if path.endswith("10-14_NO4.json"):
            return httpx.Response(200, json=today) if today is not None else httpx.Response(404)
        if path.endswith("10-15_NO4.json"):
            return httpx.Response(200, json=tomorrow) if tomorrow is not None else httpx.Response(404)
        return httpx.Response(404)
    return {"www.hvakosterstrommen.no": handler}


@pytest.mark.asyncio
async def test_spot_price_reports_the_current_hour_and_the_days_range(tmp_path, clock):
    prices = [0.30] * 14 + [0.45] + [0.30] * 9  # hour 14 local is 12:00Z, the current hour
    env = await run_feed(tmp_path, clock, "spot_price", {}, price_host(price_rows("2026-10-14", prices)))
    d = env["data"]
    assert d["now"]["nok"] == 0.45 and d["now"]["start"].startswith("2026-10-14T14:00")
    assert (d["today"]["min"], d["today"]["max"]) == (0.30, 0.45) and d["today"]["dearest"].startswith("2026-10-14T14:00") and d["tomorrow"] is None
    assert env["status"] == "nominal" and env["summary"] == "NO4 0.45 NOK/kWh now · today 0.30 to 0.45"


@pytest.mark.asyncio
async def test_spot_price_adds_tomorrow_when_published_and_goes_active_at_the_threshold(tmp_path, clock):
    today = price_rows("2026-10-14", [1.6] * 24)
    env = await run_feed(tmp_path, clock, "spot_price", {}, price_host(today, price_rows("2026-10-15", [0.2] * 12 + [0.4] * 12)))
    assert env["status"] == "active" and env["data"]["tomorrow"]["min"] == 0.2 and env["data"]["tomorrow"]["max"] == 0.4
    env = await run_feed(tmp_path, clock, "spot_price", {"active_nok_per_kwh": 2.0}, price_host(today))
    assert env["status"] == "nominal"


@pytest.mark.asyncio
async def test_spot_price_is_unknown_without_todays_prices_or_with_a_bad_zone(tmp_path, clock):
    env = await run_feed(tmp_path, clock, "spot_price", {}, price_host(None))
    assert env["status"] == "unknown" and "no prices published" in env["fetch"]["error"]
    env = await run_feed(tmp_path, clock, "spot_price", {"zone": "SE3"}, price_host(price_rows("2026-10-14", [0.3] * 24)))
    assert env["status"] == "unknown" and "NO1 to NO5" in env["fetch"]["error"]
