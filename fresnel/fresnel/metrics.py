"""Relay usage and feed reliability for the owner.

Who visits the board (visitors, pages, referrers, countries, browsers) is better answered by an analytics service in front of
the site, and this module does not try. It counts what only the relay can see: how much the API is used, how many ZIP lookups
and map tiles it served, which places visitors ask about, server errors, and how often each feed succeeded or failed.

Counts are kept per UTC day in `data/metrics/YYYY-MM-DD.json` for `retention_days`. No address, browser string or visitor
identity is recorded. Requests carrying the owner's token are left out.
"""
from __future__ import annotations

import json
import os
import re
import time
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Callable

FLUSH_EVERY = 30  # seconds between writes of today's file
TOP = 15
MAX_ZIPS = 500  # distinct ZIP codes kept per day
ZIP_RE = re.compile(r"^\d{5}$")


def _blank(day: str) -> dict:
    return {"day": day, "api_requests": 0, "zip_lookups": 0, "tiles": 0, "errors": 0, "zips": {}, "fetches": {}}


class Metrics:
    def __init__(self, root: Path, cfg, now: Callable[[], datetime]):
        self.root, self.cfg, self.now = Path(root), cfg, now
        self.started = time.time()
        self._day: dict | None = None
        self._dirty = False
        self._flushed = 0.0

    def _today(self) -> dict:
        day = self.now().astimezone(timezone.utc).strftime("%Y-%m-%d")
        if self._day is not None and self._day["day"] == day:
            return self._day
        self.flush()
        self._day = {**_blank(day), **(self._read(day) or {})}
        cutoff = (self.now().astimezone(timezone.utc) - timedelta(days=self.cfg.retention_days)).strftime("%Y-%m-%d")
        for f in self.root.glob("????-??-??.json"):
            if f.stem < cutoff:
                f.unlink(missing_ok=True)
        return self._day

    def _read(self, day: str) -> dict | None:
        try:
            return json.loads((self.root / f"{day}.json").read_text(encoding="utf-8"))
        except (FileNotFoundError, ValueError):
            return None

    def flush(self) -> None:
        if self._day is None or not self._dirty:
            return
        self.root.mkdir(parents=True, exist_ok=True)
        path = self.root / f"{self._day['day']}.json"
        tmp = path.with_name(path.name + ".tmp")
        tmp.write_text(json.dumps(self._day, separators=(",", ":")), encoding="utf-8")
        os.replace(tmp, path)
        self._dirty, self._flushed = False, time.time()

    def _touch(self) -> dict:
        self._dirty = True
        d = self._today()
        if time.time() - self._flushed >= FLUSH_EVERY:
            self.flush()
            self._dirty = True
        return d

    def request(self, *, path: str, status: int, owner: bool, zip_code: str | None) -> None:
        """Count one finished request."""
        if not self.cfg.enabled or owner or not path.startswith("/v1/") or path in ("/v1/health", "/v1/metrics"):
            return
        d = self._touch()
        if status >= 500:
            d["errors"] += 1
        if path.startswith("/v1/map/"):
            d["tiles"] += 1
            return
        d["api_requests"] += 1
        if zip_code and ZIP_RE.match(zip_code):
            d["zip_lookups"] += 1
            if zip_code in d["zips"] or len(d["zips"]) < MAX_ZIPS:
                d["zips"][zip_code] = d["zips"].get(zip_code, 0) + 1

    def fetch(self, source_id: str, ok: bool) -> None:
        """Count one upstream fetch by a source, so the report shows which feeds are failing."""
        if not self.cfg.enabled:
            return
        row = self._touch()["fetches"].setdefault(source_id, [0, 0])
        row[0 if ok else 1] += 1

    def report(self, days: int) -> dict:
        today = self._today()
        self.flush()
        end = self.now().astimezone(timezone.utc).date()
        rows = []
        for i in range(days - 1, -1, -1):
            day = (end - timedelta(days=i)).strftime("%Y-%m-%d")
            rows.append(today if day == today["day"] else {**_blank(day), **(self._read(day) or {})})
        totals = {k: sum(r[k] for r in rows) for k in ("api_requests", "zip_lookups", "tiles", "errors")}
        zips: dict[str, int] = {}
        fetches: dict[str, list[int]] = {}
        for r in rows:
            for z, n in r["zips"].items():
                zips[z] = zips.get(z, 0) + n
            for sid, (ok, bad) in r["fetches"].items():
                acc = fetches.setdefault(sid, [0, 0])
                acc[0] += ok
                acc[1] += bad
        return {"timezone": "UTC", "days": [{k: r[k] for k in ("day", "api_requests", "zip_lookups", "tiles", "errors")} for r in rows],
                "totals": totals, "places": [[z, n] for z, n in sorted(zips.items(), key=lambda kv: (-kv[1], kv[0]))[:TOP]],
                "fetches": fetches, "uptime_s": int(time.time() - self.started)}
