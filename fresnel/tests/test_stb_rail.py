"""STB freight railroad service: on-time delivery and terminal dwell against each railroad's own norm."""
from datetime import date

import pytest

from conftest import feeds, make_client, stb_feed
from fresnel.config import SourceCfg
from fresnel.relay import Relay

STEADY = [0.80] * 12


async def run(config, clock, ontime=None, dwell=None, client=None, **params):
    if params:
        config.sources["stb_rail_service"] = SourceCfg(params=params)
    data = feeds()
    data["opendata.stb.gov"] = stb_feed(ontime, dwell, **(client or {}))
    r = Relay(config, client=make_client(data=data), now=clock)
    await r.refresh("stb_rail_service")
    return r.envelope("stb_rail_service")


def by_mark(env):
    return {r["mark"]: r for r in env["data"]["railroads"]}


@pytest.mark.asyncio
async def test_steady_railroads_are_nominal_and_the_data_date_is_shown(config, clock):
    env = await run(config, clock)
    assert env["status"] == "nominal"
    assert env["summary"] == "No railroad far off its 12-week norm; data through 2026-10-09"
    assert env["data"]["through"] == "2026-10-09" and env["data"]["age_days"] == 5
    assert [r["mark"] for r in env["data"]["railroads"]] == ["BNSF", "CN", "CPKC", "CSXT", "NS", "UP"]


@pytest.mark.asyncio
async def test_a_drop_in_on_time_delivery_turns_it_active_and_names_the_railroad(config, clock):
    env = await run(config, clock, ontime={"NS": STEADY + [0.70]})
    assert env["status"] == "active"
    assert env["summary"] == "Norfolk Southern: on-time delivery 70% (-10 pts) vs 12-week norm"
    ns = by_mark(env)["NS"]
    assert ns["active"] and ns["ontime"]["baseline"] == 0.8 and ns["ontime"]["change"] == -10.0
    assert [r["mark"] for r in env["data"]["railroads"]][0] == "NS"  # active railroads list first


@pytest.mark.asyncio
async def test_a_smaller_drop_stays_nominal(config, clock):
    env = await run(config, clock, ontime={"NS": STEADY + [0.75]})  # five points, under the seven-point bar
    assert env["status"] == "nominal" and by_mark(env)["NS"]["ontime"]["change"] == -5.0
    env = await run(config, clock, ontime={"NS": STEADY + [0.75]}, ontime_drop_points=5)
    assert env["status"] == "active"


@pytest.mark.asyncio
async def test_a_rise_in_terminal_dwell_turns_it_active(config, clock):
    env = await run(config, clock, dwell={"CSXT": [22.0] * 12 + [26.4]})  # +20%
    assert env["status"] == "active"
    assert env["summary"] == "CSX: dwell 26.4 h (+20%) vs 12-week norm"
    assert by_mark(env)["CSXT"]["dwell"]["active"] and not by_mark(env)["UP"]["active"]


@pytest.mark.asyncio
async def test_a_railroad_with_too_little_history_is_not_rated(config, clock):
    env = await run(config, clock, ontime={"CPKC": [0.80, 0.80, 0.50]})
    cp = by_mark(env)["CPKC"]
    assert env["status"] == "nominal" and cp["ontime"]["baseline"] is None and not cp["active"]


@pytest.mark.asyncio
async def test_old_data_is_a_failure_not_calm(config, clock):
    env = await run(config, clock, client={"last": date(2026, 9, 11)})
    assert env["fetch"]["ok"] is False and "ended 33 days ago" in env["fetch"]["error"]


@pytest.mark.asyncio
async def test_a_railroad_missing_the_newest_week_is_named_and_not_judged(config, clock):
    # CN stopped reporting two weeks before the others, so it has no current week and cannot be called active
    env = await run(config, clock, ontime={"CN": [0.80] * 9 + [0.30]}, dwell={"CN": [22.0] * 11}, client={"lag": {"CN": 2}})
    cn = by_mark(env)["CN"]
    assert env["status"] == "nominal" and not cn["active"] and cn["ontime"]["current"] is False
    assert env["summary"].endswith("no current week: Canadian National")


@pytest.mark.asyncio
async def test_a_restated_week_replaces_the_original(config, clock):
    extra = [{"railroad_aar_reporting_mark": "UP", "fact_value_analytics": 0.60, "report_period_end_date_analytics": "2026-10-09",
              "report_amended_boolean": 1}]
    env = await run(config, clock, client={"extra": extra})
    up = by_mark(env)["UP"]
    assert up["ontime"]["value"] == 0.6 and up["active"]


@pytest.mark.asyncio
async def test_more_rows_than_one_page_are_all_read(config, clock):
    env = await run(config, clock, ontime={"NS": [0.80] * 30 + [0.60]}, baseline_weeks=30)  # 6 railroads x 31 weeks > 100 rows
    assert env["fetch"]["ok"] and by_mark(env)["NS"]["ontime"]["baseline"] == 0.8


@pytest.mark.asyncio
async def test_bad_railroad_marks_and_upstream_failure_are_visible(config, clock):
    env = await run(config, clock, railroads=['BNSF" or 1=1'])
    assert env["fetch"]["ok"] is False and "railroad marks" in env["fetch"]["error"]
    r = Relay(config, client=make_client(fail=True), now=clock)
    await r.refresh("stb_rail_service")
    assert r.envelope("stb_rail_service")["fetch"]["ok"] is False
