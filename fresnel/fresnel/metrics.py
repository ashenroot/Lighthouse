"""Traffic metrics: who uses the board, in the manner of awstats, without keeping anything that identifies a visitor.

Each request is counted into a small record for its day (visitors, visits, page loads, browsers, referrers and so on) and
the record is written to `data/metrics/YYYY-MM-DD.json`. A visitor is told apart from another by a keyed hash of address and
browser string; the key is random, lives only in memory and is replaced every day, and the hashes live only in memory too.
So nothing on disk, including the metrics files, can be turned back into an address, a visitor cannot be followed from
one day to the next, and a restart forgets who was seen earlier that day (a visitor may then be counted twice that day).

Days are UTC. Requests that carry the owner's token, your own addresses (`ignore_ips`), and anything that looks like a
robot are kept out of the visitor numbers; robots are counted on their own line.
"""
from __future__ import annotations

import hashlib
import hmac
import json
import os
import re
import secrets
import time
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Callable
from urllib.parse import urlsplit

from .limits import allowed

VISIT_GAP = 30 * 60  # seconds of silence after which the same visitor starts a new visit
FLUSH_EVERY = 30  # seconds between writes of today's file
MAX_SEEN = 50_000  # visitors remembered per day, so a flood of addresses cannot grow memory without bound
TOP = 15
MAX_KEYS = 300  # distinct values kept per table per day (referrers, 404 paths)

_BOT = re.compile(r"bot|crawl|spider|slurp|monitor|uptime|check|scan|fetch|curl|wget|python|httpx|requests|java/|go-http|libwww|okhttp|headless|preview|facebookexternalhit|\bfeed", re.I)
_BROWSERS = (("Edge", re.compile(r"Edg(e|A|iOS)?/")), ("Opera", re.compile(r"OPR/|Opera")), ("Samsung Internet", re.compile(r"SamsungBrowser")),
             ("Firefox", re.compile(r"Firefox/|FxiOS")), ("Chrome", re.compile(r"Chrome/|CriOS")), ("Safari", re.compile(r"Safari/")))
_SYSTEMS = (("iOS", re.compile(r"iPhone|iPad|iPod")), ("Android", re.compile(r"Android")), ("Windows", re.compile(r"Windows")),
            ("macOS", re.compile(r"Mac OS X|Macintosh")), ("ChromeOS", re.compile(r"CrOS")), ("Linux", re.compile(r"Linux|X11")))
_MOBILE = re.compile(r"Mobi|iPhone|iPod|Android.*Mobile")
_TABLET = re.compile(r"iPad|Tablet|Android(?!.*Mobile)")
_COUNTRY = re.compile(r"^[A-Za-z]{2}$")


def classify(agent: str) -> dict:
    """Robot or not, browser, system and device, from a User-Agent. Deliberately coarse."""
    agent = agent or ""
    if not agent or _BOT.search(agent):
        return {"bot": True}
    browser = next((n for n, rx in _BROWSERS if rx.search(agent)), "Other")
    system = next((n for n, rx in _SYSTEMS if rx.search(agent)), "Other")
    device = "Tablet" if _TABLET.search(agent) else "Mobile" if _MOBILE.search(agent) else "Desktop"
    return {"bot": False, "browser": browser, "system": system, "device": device}


def _bump(table: dict, key: str, n: int = 1) -> None:
    if key in table or len(table) < MAX_KEYS:
        table[key] = table.get(key, 0) + n


def _blank(day: str) -> dict:
    return {"day": day, "visitors": 0, "visits": 0, "page_loads": 0, "api_requests": 0, "zip_lookups": 0, "tiles": 0,
            "owner_requests": 0, "bot_requests": 0, "errors": 0, "hours": [0] * 24, "referrers": {}, "browsers": {}, "systems": {},
            "devices": {}, "countries": {}, "not_found": {}, "fetches": {}}


class Metrics:
    def __init__(self, root: Path, cfg, now: Callable[[], datetime]):
        self.root, self.cfg, self.now = Path(root), cfg, now
        self.started = time.time()
        self._day: dict | None = None
        self._salt = b""
        self._seen: dict[str, float] = {}  # visitor hash -> time last seen, today only, memory only
        self._dirty = False
        self._flushed = 0.0

    # ---------- today's record ----------
    def _today(self) -> dict:
        day = self.now().astimezone(timezone.utc).strftime("%Y-%m-%d")
        if self._day is not None and self._day["day"] == day:
            return self._day
        self.flush()
        saved = self._read(day)
        self._day = {**_blank(day), **(saved or {})}
        self._salt, self._seen = secrets.token_bytes(16), {}
        self._prune()
        return self._day

    def _path(self, day: str) -> Path:
        return self.root / f"{day}.json"

    def _read(self, day: str) -> dict | None:
        try:
            return json.loads(self._path(day).read_text(encoding="utf-8"))
        except (FileNotFoundError, ValueError):
            return None

    def flush(self) -> None:
        if self._day is None or not self._dirty:
            return
        self.root.mkdir(parents=True, exist_ok=True)
        path = self._path(self._day["day"])
        tmp = path.with_name(path.name + ".tmp")
        tmp.write_text(json.dumps(self._day, separators=(",", ":")), encoding="utf-8")
        os.replace(tmp, path)
        self._dirty, self._flushed = False, time.time()

    def _maybe_flush(self) -> None:
        if self._dirty and time.time() - self._flushed >= FLUSH_EVERY:
            self.flush()

    def _prune(self) -> None:
        cutoff = (self.now().astimezone(timezone.utc) - timedelta(days=self.cfg.retention_days)).strftime("%Y-%m-%d")
        for f in self.root.glob("????-??-??.json"):
            if f.stem < cutoff:
                f.unlink(missing_ok=True)

    # ---------- counting ----------
    def _who(self, address: str, agent: str) -> str:
        return hmac.new(self._salt, f"{address}|{agent}".encode(), hashlib.sha256).hexdigest()[:16]

    def request(self, *, path: str, method: str, status: int, address: str, agent: str, referrer: str, host: str,
                country: str | None, owner: bool, zip_lookup: bool) -> None:
        """Count one finished request. Called for every request; decides for itself what is worth recording."""
        if not self.cfg.enabled or path.startswith("/v1/metrics"):
            return
        d = self._today()
        self._dirty = True
        if owner or (self.cfg.ignore_ips and allowed(address, self.cfg.ignore_ips)):
            d["owner_requests"] += 1
            return self._maybe_flush()
        kind = ("page" if method == "GET" and path in ("/", "/index.html") and status in (200, 304) else
                "tile" if path.startswith("/v1/map/") else "api" if path.startswith("/v1/") else "other")
        if status >= 500:
            d["errors"] += 1
        if status in (404, 405) and kind != "tile":
            _bump(d["not_found"], path[:80])
        client = classify(agent)
        if client["bot"]:
            d["bot_requests"] += 1
            return self._maybe_flush()
        if kind == "other" or path == "/v1/health":
            return self._maybe_flush()  # style sheets, scripts and monitoring checks are not visitors
        if kind == "tile":
            d["tiles"] += 1
        elif kind == "api":
            d["api_requests"] += 1
            d["zip_lookups"] += int(zip_lookup)
        now = time.time()
        who = self._who(address, agent)
        last = self._seen.get(who)
        if last is None:
            d["visitors"] += 1
            if len(self._seen) < MAX_SEEN:
                self._seen[who] = now
            _bump(d["browsers"], client["browser"]); _bump(d["systems"], client["system"]); _bump(d["devices"], client["device"])
            if country and _COUNTRY.match(country):
                _bump(d["countries"], country.upper())
        if last is None or now - last > VISIT_GAP:
            d["visits"] += 1
        if who in self._seen:
            self._seen[who] = now
        if kind == "page":
            d["page_loads"] += 1
            d["hours"][self.now().astimezone(timezone.utc).hour] += 1
            ref = urlsplit(referrer).hostname if referrer else None
            _bump(d["referrers"], "(direct)" if not ref or ref == host.split(":")[0] else ref.lower())
        self._maybe_flush()

    def fetch(self, source_id: str, ok: bool) -> None:
        """Count one upstream fetch by a source, so the report shows which feeds are failing."""
        if not self.cfg.enabled:
            return
        d = self._today()
        row = d["fetches"].setdefault(source_id, [0, 0])
        row[0 if ok else 1] += 1
        self._dirty = True
        self._maybe_flush()

    # ---------- reporting ----------
    def report(self, days: int) -> dict:
        today = self._today()
        self.flush()
        end = self.now().astimezone(timezone.utc).date()
        rows = []
        for i in range(days - 1, -1, -1):
            day = (end - timedelta(days=i)).strftime("%Y-%m-%d")
            rows.append(today if day == today["day"] else {**_blank(day), **(self._read(day) or {})})
        sums = {k: sum(r[k] for r in rows) for k in ("visits", "page_loads", "api_requests", "zip_lookups", "tiles", "bot_requests", "owner_requests", "errors")}
        sums["visitor_days"] = sum(r["visitors"] for r in rows)  # a visitor on two days is counted on both
        top = {}
        for name in ("referrers", "browsers", "systems", "devices", "countries", "not_found"):
            merged: dict[str, int] = {}
            for r in rows:
                for k, v in r[name].items():
                    merged[k] = merged.get(k, 0) + v
            top[name] = [[k, v] for k, v in sorted(merged.items(), key=lambda kv: -kv[1])[:TOP]]
        hours = [sum(r["hours"][h] for r in rows) for h in range(24)]
        fetches: dict[str, list[int]] = {}
        for r in rows:
            for sid, (ok, bad) in r["fetches"].items():
                acc = fetches.setdefault(sid, [0, 0])
                acc[0] += ok; acc[1] += bad
        return {
            "timezone": "UTC", "days": [{k: r[k] for k in ("day", "visitors", "visits", "page_loads", "api_requests", "zip_lookups", "tiles", "bot_requests", "errors")} for r in rows],
            "totals": sums, "top": top, "hours": hours, "fetches": fetches, "uptime_s": int(time.time() - self.started),
        }
