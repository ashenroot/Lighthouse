"""Basemap tiles for the Airspace panel.

The panel shows a fixed window of map around the configured place. This module works out which OpenStreetMap tiles that
window needs (a dozen at most, at a zoom that shows towns but never street level) and keeps them in a disk cache, so
OpenStreetMap is asked for each tile about once a month however many people look at the board. Only tiles in the current
window are served, so the endpoint cannot be used as a general tile proxy, and visitors' browsers never contact a third party.
"""
from __future__ import annotations

import asyncio
import math
import os
import time
from pathlib import Path

import httpx

TILE_URL = "https://tile.openstreetmap.org/{z}/{x}/{y}.png"
ATTRIBUTION = "© OpenStreetMap contributors"
MAX_TILES = 12     # tiles in one window
MIN_Z, MAX_Z = 4, 10  # zoom 10 shows towns and main roads, zoom 4 a whole country; nothing finer is ever fetched
CACHE_SECONDS = 30 * 86400
RETRY_AFTER_FAILURE = 600  # seconds before a tile that failed to load is asked for again
MAX_BYTES = 250_000
MAX_GRANTED = 400  # tiles allowed at once, a few dozen places' windows
PNG = b"\x89PNG\r\n\x1a\n"


def tile_xy(lat: float, lon: float, z: int) -> tuple[float, float]:
    """Fractional tile coordinates of a point (Web Mercator, the scheme OpenStreetMap tiles use)."""
    n = 2 ** z
    r = math.radians(lat)
    return (lon + 180) / 360 * n, (1 - math.log(math.tan(r) + 1 / math.cos(r)) / math.pi) / 2 * n


def plan(lat: float, lon: float, width_nm: float, height_nm: float) -> dict:
    """The zoom, the tiles and the view rectangle (in tile units) for a window centred on a point.

    One nautical mile is the same number of tile units east or north at any point on the map, 2**z / (21600 cos(lat)),
    so the window is a true width x height nautical miles."""
    for z in range(MAX_Z, MIN_Z - 1, -1):
        cx, cy = tile_xy(lat, lon, z)
        k = 2 ** z / (21600 * math.cos(math.radians(lat)))
        x0, x1, y0, y1 = cx - width_nm / 2 * k, cx + width_nm / 2 * k, cy - height_nm / 2 * k, cy + height_nm / 2 * k
        cols, rows = range(math.floor(x0), math.floor(x1) + 1), range(math.floor(y0), math.floor(y1) + 1)
        if len(cols) * len(rows) <= MAX_TILES or z == MIN_Z:
            return {"z": z, "view": [round(v, 5) for v in (x0, y0, x1, y1)], "tiles": [[x, y] for y in rows for x in cols]}
    raise AssertionError("unreachable")


def project(p: dict, lat: float, lon: float) -> tuple[float, float]:
    """Where a point falls in the window: (0, 0) is its top-left corner and (1, 1) the bottom-right."""
    x0, y0, x1, y1 = p["view"]
    tx, ty = tile_xy(lat, lon, p["z"])
    return (tx - x0) / (x1 - x0), (ty - y0) / (y1 - y0)


class Basemap:
    def __init__(self, client: httpx.AsyncClient, root: Path):
        self.client = client
        self.root = Path(root)
        self._locks: dict[tuple, asyncio.Lock] = {}
        self._failed: dict[tuple, float] = {}
        self._granted: dict[tuple, float] = {}

    def grant(self, z: int, tiles: list) -> None:
        """Allow these tiles to be served for a day. Every place the relay is showing, the owner's and any ZIP the owner
        is looking at, grants its own window; nothing else can be asked for."""
        expires = time.time() + 86400
        for x, y in tiles:
            self._granted[(z, x, y)] = expires
        if len(self._granted) > MAX_GRANTED:
            for key, _ in sorted(self._granted.items(), key=lambda kv: kv[1])[: len(self._granted) - MAX_GRANTED]:
                del self._granted[key]

    def allowed(self, z: int, x: int, y: int) -> bool:
        return self._granted.get((z, x, y), 0) > time.time()

    def _path(self, z: int, x: int, y: int) -> Path:
        return self.root / str(z) / str(x) / f"{y}.png"

    @staticmethod
    def _fresh(path: Path) -> bool:
        try:
            return time.time() - path.stat().st_mtime < CACHE_SECONDS
        except FileNotFoundError:
            return False

    async def tile(self, z: int, x: int, y: int) -> bytes | None:
        """The PNG for one tile: from the cache while it is under a month old, otherwise fetched once. A tile that cannot
        be fetched is served stale if there is an old copy, and otherwise reported missing (the board then draws no map)."""
        path, key = self._path(z, x, y), (z, x, y)
        if self._fresh(path):
            return path.read_bytes()
        async with self._locks.setdefault(key, asyncio.Lock()):
            if self._fresh(path):
                return path.read_bytes()
            stale = path.read_bytes() if path.exists() else None
            if time.time() - self._failed.get(key, 0) < RETRY_AFTER_FAILURE:
                return stale
            try:
                resp = await self.client.get(TILE_URL.format(z=z, x=x, y=y), headers={"Accept": "image/png"})
                resp.raise_for_status()
                body = resp.content
                if not body.startswith(PNG) or len(body) > MAX_BYTES:
                    raise ValueError("not a PNG tile")
            except Exception:
                self._failed[key] = time.time()
                return stale
            self._failed.pop(key, None)
            path.parent.mkdir(parents=True, exist_ok=True)
            tmp = path.with_suffix(".tmp")
            tmp.write_bytes(body)
            os.replace(tmp, path)
            return body
