import json
import re
from datetime import date, datetime, timedelta, timezone

import httpx
import pytest
from fastapi.testclient import TestClient

from fresnel.app import create_app
from fresnel.config import Config
from fresnel.relay import Relay

NOW = datetime(2026, 10, 14, 12, 0, tzinfo=timezone.utc)


class Clock:
    def __init__(self):
        self.t = NOW

    def __call__(self):
        return self.t


DOE_PAGE = (
    "<html><body>"
    "<p>On October 12, 2026 , the U.S. Department of Energy (DOE) issued emergency DOE Order No. 202-26-50 , pursuant to section 202(c) "
    "of the Federal Power Act, to PJM Interconnection, L.L.C. (PJM) . The order directs PJM to dispatch specified units and to order their "
    "operation as needed to maintain reliability. The order is effective through January 10, 2027.</p>"
    "<p>On October 10, 2026 , the U.S. Department of Energy (DOE) issued DOE Order No. 202-26-49 , pursuant to section 202(c), "
    "to Tri-State Generation and Transmission (Tri-State) . Unit 1 remains available to operate. The order is in effect through January 8, 2027.</p>"
    "<p>On July 1, 2026 , the U.S. Department of Energy (DOE) issued DOE Order No. 202-26-30 , pursuant to section 202(c), "
    "to Duke Energy Carolinas, LLC (DEC) . The order directs DEC to dispatch specified units. The order is effective through September 29, 2026.</p>"
    "</body></html>"
)

ODIN_STATES = [{"state": "Kansas", "out": 9210, "n": 31}, {"state": "Missouri", "out": 1500, "n": 6},
               {"state": "Texas", "out": 1055, "n": 51}, {"state": "Utah", "out": None, "n": 1}]
ODIN_MO = [{"communitydescriptor": "29095", "county": "Jackson", "out": 1200, "n": 4},
           {"communitydescriptor": "29047", "county": "Clay", "out": 300, "n": 2}]


def odin_feed(request: httpx.Request) -> dict:
    q = request.url.params
    if q.get("group_by") == "state":
        return {"total_count": len(ODIN_STATES), "results": [dict(r) for r in ODIN_STATES]}
    assert q.get("where") == 'startswith(communitydescriptor,"29")'
    return {"total_count": len(ODIN_MO), "results": [dict(r) for r in ODIN_MO]}


def _gauge(lid, name, lat, lon, obs, fc="fcst_not_current", age_min=30, stage=4.0, fc_stage=-999):
    when = (NOW - timedelta(minutes=age_min)).strftime("%Y-%m-%dT%H:%M:%SZ")
    return {"lid": lid, "name": name, "latitude": lat, "longitude": lon, "state": {"abbreviation": "MO", "name": "Missouri"},
            "status": {"observed": {"primary": stage, "primaryUnit": "ft", "floodCategory": obs, "validTime": when},
                       "forecast": {"primary": fc_stage, "primaryUnit": "ft", "floodCategory": fc,
                                    "validTime": when if fc != "fcst_not_current" else "0001-01-01T00:00:00Z"}}}


GAUGES = [
    _gauge("MCIM7", "Missouri River at Kansas City", 39.11, -94.59, "minor", "moderate", stage=28.4, fc_stage=31.0),
    _gauge("BLUM7", "Blue River at Kansas City", 39.05, -94.52, "action", stage=9.1),
    _gauge("BRCM7", "Brush Creek at Kansas City", 39.03, -94.58, "no_flooding", stage=2.0),
    _gauge("LBLM7", "Little Blue River near Independence", 39.09, -94.40, "obs_not_current", age_min=60 * 30),
    _gauge("NODM7", "Unrated Creek", 39.20, -94.60, "not_defined", stage=1.0),
    _gauge("FARM7", "Far River", 41.50, -94.00, "major", stage=40.0),
]


FDIC = {"data": [
    {"data": {"NAME": "EXAMPLE BANK", "CITYST": "TOWN, KS", "FAILDATE": "10/10/2026", "QBFASSET": 50000, "RESTYPE": "FAILURE", "ID": "2"}, "score": 1},
    {"data": {"NAME": "OLD BANK", "CITYST": "PLACE, GA", "FAILDATE": "5/1/2026", "QBFASSET": 3808, "RESTYPE": "FAILURE", "ID": "1"}, "score": 1},
]}


def _doc(title, date_, subtype, number=None):
    return {"title": title, "publication_date": date_, "subtype": subtype, "document_number": "x", "html_url": "https://www.federalregister.gov/d/x",
            "executive_order_number": number}


FEDREG = {"results": [
    _doc("Improving Widget Policy", "2026-10-12", "Executive Order", "14500"),
    _doc("Declaring a National Emergency With Respect to Widgets", "2026-10-11", "Proclamation"),
    _doc("Continuation of the National Emergency With Respect to Venezuela", "2026-10-10", "Notice"),
    _doc("Old Order", "2026-08-01", "Executive Order", "14400"),
]}

SPC_CSV = (
    "Time,F_Scale,Location,County,State,Lat,Lon,Comments\n"
    "1400,UNK,3 N Liberty,Clay,MO,39.30,-94.42,(EAX)\n"
    "Time,Speed,Location,County,State,Lat,Lon,Comments\n"
    '1430,UNK,2 E Kansas City,Jackson,MO,39.10,-94.55,"Trees down, power lines (EAX)"\n'
    "1300,45,Far Town,Polk,IA,41.60,-93.60,(DMX)\n"
    "Time,Size,Location,County,State,Lat,Lon,Comments\n"
    "1440,75,Overland Park,Johnson,KS,38.98,-94.67,(EAX)\n"
)


def rss(*items, doctype=""):
    body = "".join(f"<item><title>{t}</title><link>https://example.org/{i}</link><pubDate>{d}</pubDate><description>{t} details</description></item>"
                   for i, (t, d) in enumerate(items))
    return f'<?xml version="1.0"?>{doctype}<rss version="2.0"><channel><title>x</title>{body}</channel></rss>'


BBC_RSS = rss(("Flood warnings across the north", "Wed, 14 Oct 2026 10:00:00 GMT"), ("Talks resume in Geneva", "Tue, 13 Oct 2026 20:00:00 GMT"))
OLD_RSS = rss(("Top story from 2023", "Mon, 01 May 2023 12:00:00 GMT"))


def _ioda(request):
    """Mock IODA events: Ukraine has a 3-hour outage running, Russia one that ended 5 hours ago, Taiwan fails."""
    q = request.url.params
    until = int(q["until"])
    code = q["entityCode"]
    if code == "TW":
        return httpx.Response(503, text="busy")
    events = {
        "UA": [{"location": "country/UA", "start": until - 10800, "duration": 10800, "uncertainty": None, "method": "sarima",
                "datasource": "bgp", "status": 0, "fraction": None, "score": 5400.5, "location_name": "Ukraine", "overlaps_window": True}],
        "RU": [{"location": "country/RU", "start": until - 25200, "duration": 7200, "uncertainty": None, "method": "sarima",
                "datasource": "ping-slash24", "status": 0, "fraction": None, "score": 900.0, "location_name": "Russia", "overlaps_window": True}],
    }.get(code, [])
    return {"type": "outages.events", "error": None, "data": events}


def _taf(request):
    """Mock TAFs at NOW (12:00Z): KMCI is VFR now, IFR from 16Z, with TEMPO LIFR later; KATL stays VFR; ZZZ has none."""
    t = int(NOW.timestamp())
    def period(start, end, vis, clouds, change=None):
        return {"timeFrom": t + start * 3600, "timeTo": t + end * 3600, "fcstChange": change, "visib": vis, "vertVis": None, "clouds": clouds}
    mci = {"icaoId": "KMCI", "name": "Kansas City Intl", "validTimeTo": t + 20 * 3600, "fcsts": [
        period(-3, 4, "6+", [{"cover": "SCT", "base": 8000}]),
        period(4, 10, "2", [{"cover": "BKN", "base": 700}], "FM"),
        period(6, 8, "1/2", [{"cover": "OVC", "base": 200}], "TEMPO"),
        period(10, 20, "6+", [{"cover": "FEW", "base": 12000}], "FM")]}
    atl = {"icaoId": "KATL", "name": "Atlanta Hartsfield", "validTimeTo": t + 20 * 3600, "fcsts": [
        period(-3, 20, "6+", [{"cover": "FEW", "base": 5000}, {"cover": "BKN", "base": 12000}])]}
    return [mci, atl]


def _outlooks(request):
    """Mock NOAA mapservices outlooks. A request with a geometry is the point lookup; without one it lists every area."""
    path, point = request.url.path, "geometry" in request.url.params
    spc = lambda label, valid, expire: {"attributes": {"label": label, "valid": valid, "expire": expire, "dn": 1}}
    wpc = lambda outlook, a, b: {"attributes": {"outlook": outlook, "start_time": a, "end_time": b}}
    if "SPC_wx_outlks" in path:
        today = [spc("TSTM", "202610140100", "202610151200"), spc("MRGL", "202610140100", "202610151200"), spc("SLGT", "202610140100", "202610151200")]
        feats = {"/1/": (today, today), "/9/": ([spc("TSTM", "202610151200", "202610161200")], []), "/17/": ([], [])}
    else:
        day1 = [wpc("Marginal (At Least 5%)", "2026-10-14 10:00:00", "2026-10-15 12:00:00"), wpc("Moderate (At Least 40%)", "2026-10-14 10:00:00", "2026-10-15 12:00:00")]
        feats = {"/0/": (day1, [day1[1]]), "/1/": ([wpc("Marginal (At Least 5%)", "2026-10-15 12:00:00", "2026-10-16 12:00:00")], []), "/2/": ([], [])}
    for key, (everything, here) in feats.items():
        if f"MapServer{key}query" in path:
            return {"features": here if point else everything}
    raise AssertionError(path)


EIA_KEY = "eiakey1234567890"


def _eia(request):
    """Mock api.eia.gov v2, with the shapes the real API returns: string values, newest first, a total, and an offset."""
    q = request.url.params
    if q.get("api_key") != EIA_KEY:
        return httpx.Response(403, json={"error": "API_KEY_INVALID"})
    offset, length = int(q.get("offset", 0)), int(q.get("length", 5000))
    if "/petroleum/" in request.url.path:
        areas, products = q.get_list("facets[duoarea][]"), q.get_list("facets[product][]")
        names = {"NUS": "U.S.", "R20": "PADD 2", "R1Z": "PADD 1C"}
        rows = []
        for area in areas:
            if area == "R9Z":
                continue  # an unknown region has no rows
            for product in products:
                for week in range(60):
                    day = (datetime(2026, 10, 12) - timedelta(weeks=week)).date().isoformat()
                    if day < q.get("start", "0"):
                        continue
                    price = {"NUS": {"EPMR": 3.50, "EPD2D": 6.10}}.get(area, {"EPMR": 3.40, "EPD2D": 5.00})[product]
                    if area == "R20" and product == "EPMR":
                        price = {0: 3.82, 1: 3.70, 4: 3.38}.get(week, 3.40)
                    rows.append({"period": day, "duoarea": area, "area-name": names.get(area, area), "product": product,
                                 "product-name": "x", "process": "PTE", "value": f"{price:.3f}", "units": "$/GAL"})
        rows.sort(key=lambda r: r["period"], reverse=True)
        return {"response": {"total": str(len(rows)), "data": rows[offset:offset + length]}}
    if q.get("facets[respondent][]") == "XXXX":
        return {"response": {"total": "0", "data": []}}
    types = q.get_list("facets[type][]")
    hour = lambda t: t.strftime("%Y-%m-%dT%H")
    base = NOW - timedelta(hours=2)  # the latest actual reading
    if types == ["D"]:  # the year of history: 5,900 ordinary hours, 99 at 30,000 and one bad spike
        rows = [{"period": hour(base - timedelta(hours=i)), "respondent": "SOCO", "type": "D", "value": str(90000 if i == 50 else 30000 if i < 100 else 20000)}
                for i in range(6000)]
        return {"response": {"total": "6000", "data": rows[offset:offset + length]}}
    rows = [{"period": hour(base - timedelta(hours=i)), "respondent": "SOCO", "respondent-name": "Southern Company Services, Inc. - Trans",
             "type": "D", "value": "27500" if i == 0 else "22000"} for i in range(30)]
    rows += [{"period": hour(NOW - timedelta(hours=30) + timedelta(hours=i)), "respondent": "SOCO", "type": "DF",
              "value": "28000" if i == 36 else "26000"} for i in range(43)]
    rows.sort(key=lambda r: r["period"], reverse=True)
    return {"response": {"total": str(len(rows)), "data": rows[:length]}}


AIRNOW_KEY = "airnowkey1234567"


def _airnow(request):
    """Mock AirNow's current-observation endpoint, with the shape the real one returns."""
    if request.url.params.get("API_KEY") != AIRNOW_KEY:
        return httpx.Response(401, text="Invalid API key")
    def row(param, aqi, hour="07:00"):
        return {"dateObserved": "2026-10-14", "hourObserved": hour, "localTimeZone": "EDT", "reportingAreaName": "Kansas City",
                "siteID": "1", "siteName": "Site", "parameterName": param, "nowcastAQI": aqi, "aqiCategoryName": "x"}
    return [row("PM2.5", 36), row("OZONE", 35), row("PM10", 16), row("NO2", -999)]


def _cdc_hospital(request):
    """Mock the CDC NHSN weekly hospital table (newest first, numbers as strings, like Socrata)."""
    if request.url.params.get("jurisdiction") != "MO":
        return []
    flu, covid, rsv = [90, 60, 45, 44, 40, 38], [100, 105, 110, 100, 98, 99], [25, 24, 20, 19, 18, 12]
    rows = [{"weekendingdate": f"{(date(2026, 10, 10) - timedelta(weeks=i)).isoformat()}T00:00:00.000", "pctinptbedsocc": "80.2000",
             "pcticubedsocc": "70.5", "totalconfc19hosppats": f"{covid[i]}.0", "totalconffluhosppats": f"{flu[i]}.0",
             "totalconfrsvhosppats": f"{rsv[i]}.0"} for i in range(6)]
    return rows[:int(request.url.params.get("$limit", 6))]


def _cbp_xml(updated="2026-10-14 07:40:00", pembina="56", detroit="25", port_status="Open", extra=""):
    def port(name, crossing, border, status, delay, lanes, pstatus="Open"):
        return (f"<port><border>{border}</border><port_name>{name}</port_name><crossing_name>{crossing}</crossing_name>"
                f"<port_status>{pstatus}</port_status><commercial_vehicle_lanes><standard_lanes><operational_status>{status}</operational_status>"
                f"<delay_minutes>{delay}</delay_minutes><lanes_open>{lanes}</lanes_open></standard_lanes></commercial_vehicle_lanes></port>")
    body = (port("Pembina", "", "Canadian Border", "delay", pembina, 2) + port("Detroit", "Ambassador Bridge", "Canadian Border", "delay", detroit, 6)
            + port("Laredo", "World Trade Bridge", "Mexican Border", "no delay", "0", 8)
            + port("Andrade", "", "Mexican Border", "Update Pending", "", "")
            + port("Sweetgrass", "", "Canadian Border", "no delay", "5", 2, port_status) + extra)
    date_, time_ = updated.split()
    return f"<border_wait_time><last_updated_date>{date_}</last_updated_date><last_updated_time>{time_}</last_updated_time><number_of_ports>5</number_of_ports>{body}</border_wait_time>"


def _cbp(request):
    return _cbp_xml()


def _fda_shortages(request):
    """Mock openFDA drug shortages: one record per presentation, dates as MM/DD/YYYY, paged by skip and limit."""
    def rec(name, avail, posted, category="Anesthesia"):
        return {"generic_name": name, "availability": avail, "initial_posting_date": posted, "status": "Current",
                "therapeutic_category": [category], "shortage_reason": "Demand increase", "update_date": "10/12/2026"}
    rows = [rec("Ifosfamide Injection", "Unavailable", "09/20/2026", "Oncology"), rec("Ifosfamide Injection", "Limited Availability", "06/12/2026", "Oncology"),
            rec("Ifosfamide Injection", "Available", "06/12/2026", "Oncology"), rec("Carboplatin Injection", "Available", "04/28/2023", "Oncology"),
            rec("Carboplatin Injection", "Available", "04/28/2023", "Oncology"), rec("Lisdexamfetamine Dimesylate Capsule", "Limited Availability", "07/14/2023", "Psychiatry"),
            rec("Lisdexamfetamine Dimesylate Capsule", "Limited Availability", "07/14/2023", "Psychiatry"), rec("Amoxicillin Oral Suspension", "Unvailable", "10/05/2026", "Infectious Disease")]
    q = request.url.params
    skip, limit = int(q.get("skip", 0)), int(q.get("limit", 100))
    return {"meta": {"last_updated": "2026-10-13", "results": {"skip": skip, "limit": limit, "total": len(rows)}}, "results": rows[skip:skip + limit]}


def _ms(delta: timedelta) -> int:
    return int((NOW - delta).timestamp() * 1000)


def _fire(name, lat, lon, acres, contained, age=timedelta(days=1)):
    return {"attributes": {"IncidentName": name, "POOState": "US-MO", "POOCounty": "Clay", "IncidentSize": acres,
                           "PercentContained": contained, "ModifiedOnDateTime_dt": _ms(age),
                           "InitialLatitude": lat, "InitialLongitude": lon, "IrwinID": "{x}"}}


FIRES = [
    _fire("PRAIRIE", 39.30, -94.60, 1200, 20),
    _fire("SMALL BRUSH", 39.20, -94.50, 10, 40),
    _fire("OUT FIRE", 39.15, -94.55, 800, 100),
    _fire("OLD FIRE", 39.18, -94.52, 900, 10, age=timedelta(days=20)),
    _fire("FAR FIRE", 41.50, -94.00, 5000, 0),
]


def _portwatch(request: httpx.Request) -> dict:
    import json
    q = request.url.params
    where = q["where"]
    lo = date.fromisoformat(where.split("date >= '")[1].split("'")[0])
    hi = date.fromisoformat(where.split("date <= '")[1].split("'")[0]) if "date <= '" in where else date(2026, 12, 31)
    names = re.findall(r"'([^']+)'", where.split(" AND ")[0])
    last = date(2026, 10, 11)
    hi = min(hi, last)

    def n_for(name, day):
        if name == "Strait of Hormuz":
            return 80 if day < date(2026, 3, 1) else 4
        return {"Panama Canal": 25, "Suez Canal": 40}.get(name, 20)

    days = [lo + timedelta(days=i) for i in range((hi - lo).days + 1)]
    stat = json.loads(q["outStatistics"])[0]["statisticType"]
    if stat == "max":
        return {"features": [{"attributes": {"portname": nm, "d": hi.isoformat()}} for nm in names] if days else []}
    return {"features": [{"attributes": {"portname": nm, "s": sum(n_for(nm, d) for d in days), "n": len(days)}} for nm in names]}


def status_feeds() -> dict:
    """A healthy world for the cloud and service status source: every default provider answers and says it is fine."""
    import httpx as _httpx
    from fresnel.sources.service_status import DEFAULT_PROVIDERS
    rss = "<rss><channel><title>x</title><lastBuildDate>Wed, 14 Oct 2026 11:58:00 Z</lastBuildDate></channel></rss>"
    by_kind = {"statuspage": {"status": {"indicator": "none", "description": "All Systems Operational"}, "incidents": []},
               "google_incidents": [], "slack": {"status": "ok", "active_incidents": []},
               "stripe": {"largestatus": "up", "message": "All services are online."}, "rss_open": rss, "rss_recent": rss,
               "m365_posts": [{"ServiceDisplayName": "Teams Free", "Status": "Operational"}],
               "m365_admin": {"Status": "Available", "Message": "admin center"}}
    out = {}
    for p in DEFAULT_PROVIDERS:
        url = _httpx.URL(p["url"])
        out[url.path if url.host == "status.cloud.microsoft" else url.host] = by_kind[p["kind"]]  # the two Microsoft feeds share a host
    return out


STB_MARKS = ["BNSF", "CN", "CPKC", "CSXT", "NS", "UP"]


def stb_feed(ontime=None, dwell=None, last=date(2026, 10, 9), weeks=13, extra=(), lag=None):
    """The STB Open Data Portal's records endpoint. ontime/dwell map a railroad mark to its weekly values, oldest first
    (ending at `last`); every other railroad gets a flat 0.80 / 22.0. `extra` rows are added as they are; `lag` maps a mark to
    how many weeks its series ends before `last`. Honours limit and offset."""
    ontime, dwell, lag = ontime or {}, dwell or {}, lag or {}

    def handler(request):
        is_ontime = "ep-787" in request.url.path
        mark_field = "railroad_aar_reporting_mark" if is_ontime else "railroad_mark"
        rows = []
        for mark in STB_MARKS:
            values = (ontime if is_ontime else dwell).get(mark, [0.80 if is_ontime else 22.0] * weeks)
            for i, value in enumerate(values):
                week = last - timedelta(weeks=lag.get(mark, 0) + len(values) - 1 - i)
                rows.append({mark_field: mark, "fact_value_analytics": value, "report_period_end_date_analytics": week.isoformat(),
                             "report_amended_boolean": 0 if is_ontime else None})
        rows += [dict(r) for r in extra if mark_field in r]
        rows.sort(key=lambda r: r["report_period_end_date_analytics"], reverse=True)
        q = request.url.params
        offset, limit = int(q.get("offset", 0)), int(q.get("limit", 100))
        return {"total_count": len(rows), "results": rows[offset:offset + limit]}

    return handler


def adsb_feed(rows=None, clock=None, now_offset_s=0, seen_requests=None, shape="ac"):
    """adsb v2: {"now": ms, "ac": [...]}, or with shape="aircraft" adsb.fi's area query {"now": seconds, "aircraft": [...]}. rows may be a list or a function of the request. Without a clock the feed's own time is left out."""
    def handler(request):
        if seen_requests is not None:
            seen_requests.append(str(request.url))
        ac = rows(request) if callable(rows) else (rows if rows is not None else [])
        if shape == "aircraft":  # adsb.fi's area query: the list is `aircraft` and the clock is in seconds
            body = {"aircraft": ac, "resultCount": len(ac)}
            if clock is not None:
                body["now"] = clock().timestamp() + now_offset_s
            return body
        body = {"total": len(ac), "ac": ac}
        if clock is not None:
            body["now"] = int((clock().timestamp() + now_offset_s) * 1000)
        return body
    return handler


GDACS_FEED = '<?xml version="1.0"?><rss version="2.0" xmlns:gdacs="http://www.gdacs.org"><channel></channel></rss>'


def feeds() -> dict:
    return {**status_feeds(), "www.gdacs.org": GDACS_FEED.replace("</channel>", "<item><pubDate>Mon, 12 Oct 2026 07:25:32 GMT</pubDate><gdacs:eventtype>EQ</gdacs:eventtype><gdacs:alertlevel>Green</gdacs:alertlevel></item></channel>"), "opendata.adsb.fi": lambda request: (adsb_feed([], shape="aircraft") if "/lat/" in request.url.path else adsb_feed([{"hex": "ae57d1", "t": "C30J", "lat": 30.0, "lon": -90.0, "alt_baro": 19000, "seen_pos": 0.2}]))(request),
        "api.weather.gov": {
            "features": [
                {"properties": {"id": "a1", "event": "Flood Watch", "severity": "Minor",
                                "headline": "h", "areaDesc": "Jackson", "expires": "2026-10-15T00:00:00Z"}},
                {"properties": {"id": "a2", "event": "Tornado Warning", "severity": "Extreme",
                                "headline": "h2", "areaDesc": "Jackson", "expires": "2026-10-14T13:00:00Z"}},
            ]
        },
        "services.swpc.noaa.gov": [
            ["time_tag", "Kp", "a_running", "station_count"],
            ["2026-10-14 06:00:00.000", "2.33", "9", "8"],
            ["2026-10-14 09:00:00.000", "5.00", "48", "8"],
        ],
        "www.nhc.noaa.gov": {
            "activeStorms": [
                {"id": "al092026", "name": "Nadine", "classification": "HU", "intensity": 80,
                 "pressure": 975, "latitudeNumeric": 25.1, "longitudeNumeric": -80.2,
                 "movementDir": 310, "movementSpeed": 12, "lastUpdate": "2026-10-14T09:00:00.000Z",
                 "publicAdvisory": {"url": "https://www.nhc.noaa.gov/text/x.shtml"}}
            ]
        },
        "www.cisa.gov": {
            "catalogVersion": "2026.10.14",
            "vulnerabilities": [
                {"cveID": "CVE-2026-0001", "vendorProject": "V", "product": "P", "vulnerabilityName": "N",
                 "dateAdded": "2026-10-14", "dueDate": "2026-11-04", "knownRansomwareCampaignUse": "Unknown"},
                {"cveID": "CVE-2020-0002", "vendorProject": "V", "product": "P", "vulnerabilityName": "Old",
                 "dateAdded": "2021-01-01", "dueDate": "2021-02-01", "knownRansomwareCampaignUse": "Known"},
            ],
        },
        "/products/noaa-scales.json": {
            "0": {"R": {"Scale": "0", "Text": "none"}, "S": {"Scale": "0", "Text": "none"}, "G": {"Scale": "1", "Text": "minor"}},
            "1": {"DateStamp": "2026-10-15", "R": {"Scale": None, "MinorProb": "20", "MajorProb": "5"}, "S": {"Scale": None, "Prob": "5"}, "G": {"Scale": "0"}},
        },
        "nasstatus.faa.gov": (
            "<AIRPORT_STATUS_INFORMATION><Delay_type><Name>Ground Delay Programs</Name><Ground_Delay_List>"
            "<Ground_Delay><ARPT>MCI</ARPT><Reason>weather</Reason><Avg>1 hour</Avg></Ground_Delay>"
            "<Ground_Delay><ARPT>BOS</ARPT><Reason>x</Reason></Ground_Delay></Ground_Delay_List></Delay_type>"
            "<Delay_type><Name>Airport Closures</Name><Airport_Closure_List><Airport><ARPT>DEN</ARPT>"
            "<Reason>NOTAM</Reason></Airport></Airport_Closure_List></Delay_type></AIRPORT_STATUS_INFORMATION>"
        ),
        "usdmdataservices.unl.edu": [
            {"mapDate": "2026-10-06T00:00:00", "county": "Jackson County", "none": 0, "d0": 100, "d1": 73.19, "d2": 60.0, "d3": 0, "d4": 0},
            {"mapDate": "2026-09-29T00:00:00", "county": "Jackson County", "none": 0, "d0": 100, "d1": 70, "d2": 8, "d3": 0, "d4": 0},
        ],
        "waterservices.usgs.gov": {"value": {"timeSeries": [
            {"sourceInfo": {"siteCode": [{"value": "02204130"}], "siteName": "HONEY CREEK", "geoLocation": {"geogLocation": {"latitude": 39.0, "longitude": -94.6}}},
             "variable": {"noDataValue": -999999.0},
             "values": [{"value": [{"value": "1.50", "dateTime": "2026-10-13T12:00:00.000-04:00"},
                                   {"value": "-999999", "dateTime": "2026-10-13T12:15:00.000-04:00"},
                                   {"value": "2.50", "dateTime": "2026-10-14T11:00:00.000-04:00"}]}]},
            {"sourceInfo": {"siteCode": [{"value": "99999999"}], "siteName": "FAR CREEK", "geoLocation": {"geogLocation": {"latitude": 33.8, "longitude": -84.9}}},
             "variable": {"noDataValue": -999999.0},
             "values": [{"value": []}]},
        ]}},
        "/resource/ua7e-t2fy.json": _cdc_hospital,
        "/drug/shortages.json": _fda_shortages,
        "bwt.cbp.gov": _cbp,
        "data.cdc.gov": [
            {"state_territory": "Georgia", "week_end": "2026-10-03T00:00:00.000", "pathogen_target": "SARS-CoV-2", "site_wval_category": "High"},
            {"state_territory": "Georgia", "week_end": "2026-10-03T00:00:00.000", "pathogen_target": "SARS-CoV-2", "site_wval_category": "Very High"},
            {"state_territory": "Georgia", "week_end": "2026-10-03T00:00:00.000", "pathogen_target": "RSV", "site_wval_category": "Low"},
            {"state_territory": "Georgia", "week_end": "2026-09-26T00:00:00.000", "pathogen_target": "RSV", "site_wval_category": "Very High"},
        ],
        "api.fda.gov": {"results": [
            {"recall_number": "F-1", "classification": "Class I", "recalling_firm": "A", "product_description": "p", "reason_for_recall": "r",
             "report_date": "20261013", "distribution_pattern": "Nationwide", "event_id": "1"},
            {"recall_number": "F-2b", "classification": "Class I", "recalling_firm": "A", "product_description": "p2", "reason_for_recall": "r", "report_date": "20261013", "distribution_pattern": "Nationwide", "event_id": "1"},
            {"recall_number": "F-2", "classification": "Class I", "recalling_firm": "B", "product_description": "p", "reason_for_recall": "r",
             "report_date": "20261013", "distribution_pattern": "MN, WI", "event_id": "2"},
            {"recall_number": "F-3", "classification": "Class II", "recalling_firm": "C", "product_description": "p", "reason_for_recall": "r",
             "report_date": "20261001", "distribution_pattern": "Distributed in TX, MO and FL", "event_id": "3"},
        ]},
        "www.saferproducts.gov": [
            {"RecallNumber": "27017", "RecallDate": "2026-10-08T00:00:00", "Title": "Bike recall", "URL": "https://cpsc/x",
             "Hazards": [{"Name": "Lock nut can loosen"}]},
        ],
        "earthquake.usgs.gov": {
            "features": [
                {"id": "us1", "properties": {"mag": 4.6, "place": "10 km N of Somewhere, MO",
                                             "time": int(NOW.timestamp() * 1000) - 3600_000, "url": "https://e/us1"}},
                {"id": "us2", "properties": {"mag": 2.7, "place": "far", "time": int(NOW.timestamp() * 1000) - 5 * 86400_000, "url": "https://e/us2"}},
            ]
        },
        "aviationweather.gov": [
            {"icaoId": "KMCI", "name": "Kansas City Intl, MO, US", "obsTime": int(NOW.timestamp()) - 600, "fltCat": "LIFR", "visib": 1,
             "wspd": 3, "wxString": "BR", "clouds": [{"cover": "BKN", "base": 300}, {"cover": "OVC", "base": 13000}]},
            {"icaoId": "KATL", "name": "Atlanta, GA, US", "obsTime": int(NOW.timestamp()) - 3 * 3600 - 60, "fltCat": "VFR", "visib": "10+", "clouds": []},
        ],
        "/api/data/taf": _taf,
        "api.eia.gov": _eia,
        "www.airnowapi.org": _airnow,
        "mapservices.weather.noaa.gov": _outlooks,
        "api.water.noaa.gov": lambda request: {"gauges": [dict(g) for g in GAUGES]},
        "services9.arcgis.com": _portwatch,
        "api.fdic.gov": FDIC,
        "opendata.stb.gov": stb_feed(),
        "www.federalregister.gov": FEDREG,
        "www.spc.noaa.gov": SPC_CSV,
        "feeds.bbci.co.uk": BBC_RSS,
        "feeds.npr.org": OLD_RSS,
        "api.ioda.inetintel.cc.gatech.edu": _ioda,
        "services3.arcgis.com": lambda request: {"features": [dict(f) for f in FIRES]},
        "air-quality-api.open-meteo.com": {"current": {
            "time": "2026-10-14T11:00", "us_aqi": 112, "pm2_5": 41.0, "pm10": 50.0, "ozone": 60.0,
            "us_aqi_pm2_5": 112, "us_aqi_pm10": 45, "us_aqi_ozone": 30}},
        "ornl.opendatasoft.com": odin_feed,
        "www.energy.gov": DOE_PAGE,
        "www.nerc.com": {"items": [
            {"documentResult": {"title": "Level 3 Computational Load Alert.pdf", "modifiedDate": "May 4, 2026", "extension": "PDF",
                                "url": "/globalassets/programs/bpsa/alerts/level-3-computational-load-alert.pdf"}},
            {"documentResult": {"title": "NERC Alert Level 2  Large Loads.pdf", "modifiedDate": "September 15, 2025", "extension": "PDF",
                                "url": "/globalassets/programs/bpsa/alerts/2025/nerc-alert-level-2--large-loads.pdf"}},
            {"documentResult": {"title": "Presentation Level 3 Alert Essential Actions Webinar", "modifiedDate": "May 8, 2023",
                                "extension": "PDF", "url": "/globalassets/programs/bpsa/alerts/2023/webinar.pdf"}},
            {"documentResult": {"title": "Inverter Alert", "modifiedDate": "May 8, 2023", "extension": "PDF",
                                "url": "/globalassets/programs/other/inverter-alert.pdf"}},
        ]},
        "www.fema.gov": {
            "DisasterDeclarationsSummaries": [
                {"disasterNumber": 4999, "declarationType": "DR", "declarationTitle": "SEVERE STORMS",
                 "incidentType": "Severe Storm", "declarationDate": "2026-10-01T00:00:00.000Z",
                 "incidentBeginDate": "2026-09-28T00:00:00.000Z", "designatedArea": "Jackson (County)",
                 "iaProgramDeclared": True, "paProgramDeclared": False, "hmProgramDeclared": True},
                {"disasterNumber": 4999, "declarationType": "DR", "declarationTitle": "SEVERE STORMS",
                 "declarationDate": "2026-10-01T00:00:00.000Z", "designatedArea": "Other (County)"},
            ]
        },
    }


def make_client(fail: bool = False, data: dict | None = None) -> httpx.AsyncClient:
    data = data or feeds()

    sent: list = []

    def handler(request: httpx.Request) -> httpx.Response:
        if request.method == "POST" and request.url.host == "ntfy.sh":
            sent.append(request)
            return httpx.Response(200, json={})
        if fail:
            raise httpx.ConnectError("boom https://api.weather.gov/?point=39.1000,-94.6000")
        payload = data.get(request.url.path) or data[request.url.host]
        if callable(payload):
            payload = payload(request)
        if isinstance(payload, httpx.Response):
            return payload
        if isinstance(payload, str):
            return httpx.Response(200, text=payload)
        return httpx.Response(200, json=payload)

    client = httpx.AsyncClient(transport=httpx.MockTransport(handler))
    client.sent = sent
    return client


@pytest.fixture(autouse=True)
def no_adsb_gap(monkeypatch):
    monkeypatch.setattr("fresnel.sources.adsb_airspace.GAP_S", 0.0)
    monkeypatch.setattr("fresnel.sources.adsb_airspace._next_slot", 0.0)  # a 429 test holds the gate; restored so no later test waits


@pytest.fixture
def clock():
    return Clock()


@pytest.fixture
def config(tmp_path):
    return Config.model_validate({
        "location": {"name": "Kansas City, MO", "lat": 39.1012, "lon": -94.5783, "state": "MO", "county_fips": "29095"},
        "server": {"data_dir": str(tmp_path / "data")},
        "push": {"brief": {}, "context": {}},
        "sources": {"faa_airports": {"params": {"airports": ["mci"]}},
                    "usgs_gauges": {"params": {"flood_stage_ft": {"02204130": 2.0}}}},
    })


@pytest.fixture
def relay(config, clock):
    return Relay(config, client=make_client(), now=clock)


@pytest.fixture
def tokens(relay):
    known = {"brief", "context"}
    return {
        "all": relay.tokens.add("all-job", ["*"], known),
        "brief": relay.tokens.add("brief-job", ["brief"], known),
        "context": relay.tokens.add("ctx-job", ["context"], known),
    }


@pytest.fixture
def api(config, relay):
    with TestClient(create_app(config, relay=relay, start_background=False)) as c:
        yield c


def brief_payload(**over):
    body = {"generated_at": "2026-10-14T11:00:00Z", "model": "claude", "format": "markdown",
            "title": "Daily brief", "body": "All quiet.\x00"}
    body.update(over)
    return body


def auth(token):
    return {"Authorization": f"Bearer {token}"}
