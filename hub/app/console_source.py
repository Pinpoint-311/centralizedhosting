"""Settings from the regional console instead of a hand-edited file.

With HUB_CONSOLE_URL and HUB_CONSOLE_TOKEN set, the hub asks the console for
GET /api/regional/hub-config at start and every HUB_CONSOLE_POLL_SECONDS. The
console holds everything residents see (members, contacts, road owners) and
the members' API keys; the hub's own deployment keeps what is tied to its
disk and network: the geodata files, the proxy ranges, string overrides and a
header logo file. Those still come from the HUB_CONFIG file, which then only
needs `geodata`.

A console outage must never take the front door down, so the last good answer
is kept at HUB_CONSOLE_CACHE and used when the console cannot be reached at
start. A new answer that does not validate is logged and ignored.

Each config revision gets its own complete app (create_app), and ConsoleApp
dispatches to whichever is current. Swapping is one reference assignment, so
a request in flight finishes on the state it started with; the old state is
closed a while later.
"""
from __future__ import annotations

import asyncio
import html
import json
import logging
import os
import tempfile
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Callable, Dict, Optional, Tuple

import httpx
from fastapi import FastAPI
from pydantic import ValidationError

from .config import HubConfig, resolve_paths
from .media import sniff

log = logging.getLogger("hub.console")

CONFIG_PATH = "/api/regional/hub-config"
TIMEOUT = httpx.Timeout(10.0)
# Parts of HubConfig that stay with the hub's own deployment.
LOCAL_KEYS = ("geodata", "proxy_trusted_cidrs", "strings")
SEAL_MAX = 2 * 1024 * 1024
SEAL_TYPES = {"image/png", "image/jpeg", "image/webp"}
# How long a replaced state stays open for requests that started on it
# (the slowest upstream call is a photo screen or a filing, well under this).
RETIRE_AFTER = 120.0


class ConsoleError(Exception):
    """The console could not be reached, or answered something unusable."""


@dataclass
class Snapshot:
    revision: str
    enabled: bool
    cfg: HubConfig
    keys: Dict[str, Optional[str]]
    seals: Dict[str, Tuple[bytes, str]] = field(default_factory=dict)
    # Started from the cache: the first answer from the console is applied
    # even at the same revision (it may bring seals the cache could not).
    from_cache: bool = False


class ConsoleSource:
    """Fetches and interprets the console's answer. Blocking (httpx.Client):
    the first load runs before there is an event loop; the poller runs it in
    a worker thread."""

    def __init__(self, url: str, token: str, *, cache_path: str, local_path: Optional[str] = None,
                 transport: Optional[httpx.BaseTransport] = None):
        self.url = url.rstrip("/")
        self.token = token
        self.cache_path = Path(cache_path)
        self.local_path = Path(local_path) if local_path else None
        self.transport = transport
        # seal URL -> (bytes, type): fetched once, kept across revisions.
        self._seals: Dict[str, Tuple[bytes, str]] = {}

    def _client(self) -> httpx.Client:
        return httpx.Client(timeout=TIMEOUT, transport=self.transport, follow_redirects=False,
                            headers={"User-Agent": "PinpointHub/1.0"})

    # ------------------------------------------------------------ fetching
    def fetch(self) -> Dict[str, Any]:
        try:
            with self._client() as c:
                resp = c.get(self.url + CONFIG_PATH, headers={"Authorization": f"Bearer {self.token}"})
        except httpx.HTTPError as exc:
            raise ConsoleError(f"unreachable ({type(exc).__name__})") from None
        if resp.status_code != 200:
            raise ConsoleError(f"status {resp.status_code}")
        try:
            return resp.json()
        except ValueError:
            raise ConsoleError("not JSON") from None

    def read_cache(self) -> Optional[Dict[str, Any]]:
        try:
            return json.loads(self.cache_path.read_text(encoding="utf-8"))
        except FileNotFoundError:
            return None
        except (OSError, ValueError) as exc:
            log.error("console cache unreadable", extra={"path": str(self.cache_path), "error": type(exc).__name__})
            return None

    def write_cache(self, raw: Dict[str, Any]) -> None:
        """Atomically, owner-only: the answer holds the members' API keys."""
        try:
            self.cache_path.parent.mkdir(parents=True, exist_ok=True)
            fd, tmp = tempfile.mkstemp(dir=self.cache_path.parent, prefix=".console-", suffix=".tmp")
            try:
                os.fchmod(fd, 0o600)
                with os.fdopen(fd, "w", encoding="utf-8") as f:
                    json.dump(raw, f, separators=(",", ":"))
                    f.flush()
                    os.fsync(f.fileno())
                os.replace(tmp, self.cache_path)
            except BaseException:
                try:
                    os.unlink(tmp)
                except OSError:
                    pass
                raise
        except OSError as exc:
            # Running on a good config matters more than caching it.
            log.error("console cache not written", extra={"path": str(self.cache_path), "error": type(exc).__name__})

    # ------------------------------------------------------------ interpreting
    def _local(self) -> Tuple[Dict[str, Any], Path]:
        if self.local_path and self.local_path.is_file():
            data = json.loads(self.local_path.read_text(encoding="utf-8"))
            return (data if isinstance(data, dict) else {}), self.local_path.resolve().parent
        return {}, Path.cwd()

    def parse(self, raw: Any) -> Snapshot:
        """The console's answer as a validated config, or ConsoleError. Never
        puts a key into the error text."""
        if not isinstance(raw, dict):
            raise ConsoleError("answer is not an object")
        revision, enabled = raw.get("revision"), raw.get("enabled")
        remote, api_keys = raw.get("config"), raw.get("api_keys") or {}
        if not isinstance(revision, str) or not revision or not isinstance(enabled, bool) \
                or not isinstance(remote, dict) or not isinstance(api_keys, dict):
            raise ConsoleError("answer lacks revision, enabled, config or api_keys")
        local, base = self._local()
        data = {k: v for k, v in json.loads(json.dumps(remote)).items() if k not in LOCAL_KEYS}
        data.update({k: local[k] for k in LOCAL_KEYS if k in local})
        # The console keys non-members by slug; the hub by the municipality
        # name in the geodata. An entry naming its municipality is re-keyed.
        nm = data.get("non_members")
        if isinstance(nm, dict):
            data["non_members"] = {
                (v.get("municipality") or k if isinstance(v, dict) else k):
                    ({kk: vv for kk, vv in v.items() if kk != "municipality"} if isinstance(v, dict) else v)
                for k, v in nm.items()}
        # File paths are the hub's own: never taken from the console.
        for m in (data.get("members") or {}).values() if isinstance(data.get("members"), dict) else ():
            if isinstance(m, dict):
                m.pop("seal_path", None)
        fd = data.get("frontdoor") if isinstance(data.get("frontdoor"), dict) else {}
        fd = {k: v for k, v in fd.items() if k != "logo_path"}
        logo = local["frontdoor"].get("logo_path") if isinstance(local.get("frontdoor"), dict) else None
        if logo:
            fd["logo_path"] = logo
        data["frontdoor"] = fd
        try:
            cfg = HubConfig.model_validate(data)
        except ValidationError as exc:
            where = "; ".join(".".join(str(p) for p in e["loc"]) or "config" for e in exc.errors()[:5])
            raise ConsoleError(f"config does not validate ({where})") from None
        resolve_paths(cfg, base)
        # Keys only for Pinpoint members: a member on another provider has none.
        keys = {mid: (api_keys.get(m.api_key_env) if isinstance(api_keys.get(m.api_key_env), str) else None) or None
                for mid, m in cfg.members.items() if m.is_pinpoint}
        return Snapshot(revision, enabled, cfg, keys, self._load_seals(cfg))

    def _load_seals(self, cfg: HubConfig) -> Dict[str, Tuple[bytes, str]]:
        """Seals named by URL, fetched once each and served by the hub itself:
        the console is on the host's own network, out of residents' reach, and
        the page's CSP admits images from the hub only."""
        out: Dict[str, Tuple[bytes, str]] = {}
        for mid, m in cfg.members.items():
            url = m.seal_url
            if not url:
                continue
            if url.startswith("/"):
                url = self.url + url
            elif not url.startswith(("http://", "https://")):
                log.warning("seal url ignored", extra={"member": mid})
                continue
            if url not in self._seals:
                image = self._fetch_seal(url)
                if image is None:
                    log.warning("seal not loaded", extra={"member": mid})
                    continue
                self._seals[url] = image
            out[mid] = self._seals[url]
        return out

    def _fetch_seal(self, url: str) -> Optional[Tuple[bytes, str]]:
        # No Authorization header: uploads are public, and the token must not
        # go to whatever host a seal URL names.
        try:
            with self._client() as c, c.stream("GET", url) as resp:
                if resp.status_code != 200:
                    return None
                body = b""
                for chunk in resp.iter_bytes():
                    body += chunk
                    if len(body) > SEAL_MAX:
                        return None
        except httpx.HTTPError:
            return None
        kind = sniff(body[:16])
        return (body, kind) if kind in SEAL_TYPES else None

    def first_load(self) -> Snapshot:
        """At start: the console, else the cache, else stop with a clear reason."""
        try:
            raw = self.fetch()
            snap = self.parse(raw)
        except ConsoleError as exc:
            log.warning("console config unavailable at start; trying cache", extra={"reason": str(exc)})
        else:
            self.write_cache(raw)
            log.info("config from console", extra={"revision": snap.revision, "enabled": snap.enabled})
            return snap
        cached = self.read_cache()
        if cached is None:
            log.error("no config: the console is unavailable and there is no cache",
                      extra={"cache": str(self.cache_path)})
            raise SystemExit("hub: no config (console unavailable, no cache at %s)" % self.cache_path)
        try:
            snap = self.parse(cached)
        except ConsoleError as exc:
            log.error("no config: the console is unavailable and the cache is invalid", extra={"reason": str(exc)})
            raise SystemExit("hub: no config (console unavailable, cache invalid)") from None
        log.warning("config from cache", extra={"revision": snap.revision, "enabled": snap.enabled})
        snap.from_cache = True
        return snap

    def poll(self, current_revision: Optional[str]) -> Optional[Tuple[Snapshot, Dict[str, Any]]]:
        """A new valid snapshot (and its raw answer), or None when unchanged."""
        raw = self.fetch()
        if isinstance(raw, dict) and raw.get("revision") == current_revision:
            return None
        return self.parse(raw), raw


# --------------------------------------------------------------------------- dispatch
@dataclass
class State:
    snapshot: Snapshot
    app: FastAPI

    @property
    def hub(self):
        return self.app.state.hub


def holding_page(area_name: str) -> bytes:
    name = html.escape(area_name)
    return (f'<!doctype html><html lang="en"><head><meta charset="utf-8">'
            f'<meta name="viewport" content="width=device-width, initial-scale=1">'
            f'<title>{name}</title></head><body><main><h1>{name}</h1>'
            f'<p>Online reporting is not available yet.</p></main></body></html>').encode()


class ConsoleApp:
    """ASGI app that serves the current state and replaces it on a new revision."""

    def __init__(self, source: ConsoleSource, build: Callable[[Snapshot, Optional[State]], FastAPI],
                 *, poll_seconds: float = 60.0):
        self.source = source
        self.build = build
        self.poll_seconds = poll_seconds
        self.retire_after = RETIRE_AFTER
        self.current = self._make(source.first_load(), None)
        self._task: Optional[asyncio.Task] = None
        self._retiring: set = set()

    @property
    def state(self):  # app.state.hub, as on the FastAPI app
        return self.current.app.state

    def _make(self, snap: Snapshot, old: Optional[State]) -> State:
        return State(snap, self.build(snap, old))

    async def refresh(self) -> bool:
        """One poll. True when a new state was swapped in."""
        try:
            snap = self.current.snapshot
            got = await asyncio.to_thread(self.source.poll, None if snap.from_cache else snap.revision)
        except ConsoleError as exc:
            log.warning("console config not applied; keeping the current one", extra={"reason": str(exc)})
            return False
        if got is None:
            return False
        snap, raw = got
        old = self.current
        try:
            new = self._make(snap, old)
        except Exception as exc:
            log.error("console config not applied; keeping the current one",
                      extra={"reason": f"build failed ({type(exc).__name__})"})
            return False
        self.current = new
        await asyncio.to_thread(self.source.write_cache, raw)
        log.info("config from console", extra={"revision": snap.revision, "enabled": snap.enabled,
                                                "previous": old.snapshot.revision})
        task = asyncio.create_task(self._retire(old))
        self._retiring.add(task)
        task.add_done_callback(self._retiring.discard)
        return True

    async def _retire(self, old: State) -> None:
        try:
            await asyncio.sleep(self.retire_after)
        finally:  # also on shutdown, which cancels the wait
            await old.hub.aclose()

    async def _poll(self) -> None:
        while True:
            await asyncio.sleep(self.poll_seconds)
            try:
                await self.refresh()
            except Exception:
                log.exception("console poll failed")

    async def __call__(self, scope, receive, send):
        if scope["type"] == "lifespan":
            return await self._lifespan(receive, send)
        state = self.current  # read once: this request stays on it
        if scope["type"] == "http" and not state.snapshot.enabled:
            path = scope.get("path", "")
            # Transfers are between members' staff, not residents: they work
            # while the resident front door is still closed.
            if path != "/health" and not path.startswith(("/static/", "/assets/")) \
                    and path != "/api/transfer" and not path.startswith("/api/transfer/"):
                return await self._closed(state, path, send)
        await state.app(scope, receive, send)

    async def _closed(self, state: State, path: str, send) -> None:
        if path.startswith("/api/"):
            body = json.dumps({"error": "unavailable",
                               "message": "Online reporting is not available yet."}).encode()
            ctype = b"application/json"
        else:
            body = holding_page(state.snapshot.cfg.county.name)
            ctype = b"text/html; charset=utf-8"
        await send({"type": "http.response.start", "status": 503, "headers": [
            (b"content-type", ctype), (b"content-length", str(len(body)).encode()),
            (b"cache-control", b"no-store"), *state.hub.security_headers]})
        await send({"type": "http.response.body", "body": body})

    async def _lifespan(self, receive, send) -> None:
        while True:
            message = await receive()
            if message["type"] == "lifespan.startup":
                if self.poll_seconds > 0:
                    self._task = asyncio.create_task(self._poll())
                await send({"type": "lifespan.startup.complete"})
            elif message["type"] == "lifespan.shutdown":
                if self._task:
                    self._task.cancel()
                retiring = list(self._retiring)
                for t in retiring:
                    t.cancel()
                await asyncio.gather(*retiring, return_exceptions=True)
                await self.current.hub.aclose()
                await send({"type": "lifespan.shutdown.complete"})
                return
