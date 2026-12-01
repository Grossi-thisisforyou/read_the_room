"""The network side: one aiohttp server on port 8765, plus UDP 8766 and TCP 8767.

    ws://<pi>:8765/ws        WebSocket, everyone (first message: hello with a role)
    POST /api/sensor         one envelope or a JSON array of them (N900 fallback)
    POST /api/frame          one frame envelope
    GET  /status             JSON health
    GET  /phone/...          static files from infinite_jest/phone/
    GET  /                   a tiny control page for Baby's laptop
    UDP 8766                 one sensor envelope per datagram
    TCP 8767                 raw back-to-back JPEGs from the N900 camera (gstreamer)

Nothing here stores anything: messages go straight into the engine.
"""
from __future__ import annotations

import asyncio
import ipaddress
import logging
import time
from pathlib import Path

from aiohttp import WSMsgType, web

from . import plugins, protocol as P
from .engine import Engine
from .machine import Machine
from .plugins import REPO_ROOT

log = logging.getLogger("showengine.hub")

PHONE_DIR = REPO_ROOT / "infinite_jest" / "phone"
CONTROL_PAGE = Path(__file__).with_name("control.html")
try:
    VERSION = (Path(__file__).resolve().parents[2] / "VERSION.txt").read_text().split()[0]
except (OSError, IndexError):
    VERSION = ""
MAX_JPEG_BUFFER = 1024 * 1024
# roles that can change what the wall shows or end a visit; only granted to these peers
PRIVILEGED_ROLES = {"control", "oracle", "profiler"}
MAX_PENDING = 64   # unsent messages queued for one client before we skip it (a stuck reader)
THERMAL = Path("/sys/class/thermal/thermal_zone0/temp")


def cpu_temp(path: Path = THERMAL) -> float | None:
    """SoC temperature in C, or None. A Pi 5 throttles from 80 C (hard at 85 C):
    a failed Active Cooler shows up here before the picture starts to stutter."""
    try:
        return round(int(path.read_text().strip()) / 1000.0, 1)
    except (OSError, ValueError):
        return None


class Hub:
    def __init__(self, engine: Engine, cfg: dict):
        self.engine = engine
        self.cfg = cfg
        self.clients: dict[web.WebSocketResponse, str] = {}
        self._pending: dict[web.WebSocketResponse, int] = {}
        self.dropped = 0
        self.started = time.monotonic()
        self.fps = 0.0
        self.last_frame_ts: float | None = None   # wall clock of the last finished frame loop pass
        self._runner: web.AppRunner | None = None
        self._udp = None
        self._tcp: asyncio.base_events.Server | None = None
        self.udp_seq: dict[str, int] = {"received": 0, "lost": 0}
        self._last_seq: int | None = None
        self.privileged = _networks(cfg["network"].get("privileged_from", ["127.0.0.1", "::1", "192.168.1.0/24"]))
        engine.emit = self.emit
        self.machine = Machine()           # the backstage page's numbers (GET /machine), measured only when asked

    def _grant(self, role: str, peer: str | None) -> str:
        """The role a hello asked for, if this peer may have it; else plain 'phone'."""
        if role not in P.ROLES:
            return "phone"
        if role in PRIVILEGED_ROLES and not _allowed(peer, self.privileged):
            plugins.report(log, "role", f"{peer} asked for role {role}; not in network.privileged_from, "
                           "treated as phone", exc_info=False, level=logging.WARNING)
            return "phone"
        return role

    # ----------------------------------------------------------- outgoing
    def emit(self, msg: dict, roles: set[str] | None) -> None:
        if not self.clients:
            return
        text = self._encode(msg)
        if text is None:
            return
        for ws, role in list(self.clients.items()):
            if roles is None or role in roles:
                self._queue(ws, text)

    def emit_to(self, ws: web.WebSocketResponse, msg: dict) -> None:
        text = self._encode(msg)
        if text is not None:
            self._queue(ws, text)

    def _encode(self, msg: dict) -> str | None:
        try:
            return P.encode(msg)
        except (ValueError, TypeError, RecursionError):
            plugins.report(log, "emit", f"could not encode a {str(msg.get('type'))[:20]!r} message; dropped")
            return None

    def _queue(self, ws: web.WebSocketResponse, text: str) -> None:
        if ws.closed:
            self.clients.pop(ws, None)
            return
        n = self._pending.get(ws, 0)
        if n >= MAX_PENDING:          # it stopped reading: don't queue its messages forever
            self.dropped += 1
            return
        self._pending[ws] = n + 1
        asyncio.ensure_future(self._send(ws, text))

    async def _send(self, ws: web.WebSocketResponse, text: str) -> None:
        try:
            await ws.send_str(text)
        except Exception:
            self.clients.pop(ws, None)
        finally:
            if ws in self._pending:
                self._pending[ws] -= 1

    def _handle(self, msg: dict, role: str) -> None:
        """Into the engine; a bug there costs one message, not the connection or the UDP lane."""
        try:
            self.engine.handle(msg, role)
        except Exception:
            plugins.report(log, "handle", f"engine failed on a {msg['type'][:20]!r} message")

    # ----------------------------------------------------------- http + ws
    def app(self) -> web.Application:
        app = web.Application(client_max_size=P.MAX_MESSAGE_BYTES)
        app.router.add_get("/ws", self.ws_handler)
        app.router.add_post("/api/sensor", self.post_sensor)
        app.router.add_post("/api/frame", self.post_frame)
        app.router.add_get("/status", self.get_status)
        app.router.add_get("/machine", self.get_machine)
        app.router.add_get("/", self.get_control)
        app.router.add_get("/page/{name}", self.get_control)
        if PHONE_DIR.is_dir():
            app.router.add_static("/phone/", PHONE_DIR, show_index=False)
        return app

    async def ws_handler(self, request: web.Request) -> web.WebSocketResponse:
        ws = web.WebSocketResponse(heartbeat=20, max_msg_size=P.MAX_MESSAGE_BYTES)
        await ws.prepare(request)
        self.clients[ws] = "phone"        # until it says hello
        peer = request.remote
        log.info("client connected from %s", peer)
        try:
            async for raw in ws:
                if raw.type not in (WSMsgType.TEXT, WSMsgType.BINARY):
                    continue
                try:
                    msg = P.decode(raw.data)
                except P.BadMessage as e:
                    self.engine.stats["bad"] += 1
                    log.debug("bad message from %s: %s", peer, e)
                    continue
                if msg["type"] == P.HELLO:
                    role = str(msg["data"].get("role", "phone"))
                    self.clients[ws] = self._grant(role, peer)
                    log.info("%s is %s", peer, self.clients[ws])
                    self.emit_to(ws, P.make(P.STATE, self.engine.state))
                    continue
                self._handle(msg, self.clients.get(ws, "phone"))
        finally:
            self.clients.pop(ws, None)
            self._pending.pop(ws, None)
            log.info("client %s left", peer)
        return ws

    async def post_sensor(self, request: web.Request) -> web.Response:
        try:
            parsed = P.loads(await request.read())
        except Exception:
            return web.json_response({"ok": False, "error": "not JSON"}, status=400)
        items = parsed if isinstance(parsed, list) else [parsed]
        n = 0
        for item in items[:100]:
            try:
                msg = P.check(item)
            except P.BadMessage:
                continue
            if msg["type"] in (P.SENSOR, P.FRAME, P.ANSWER):
                self._handle(msg, "phone")
                n += 1
        return web.json_response({"ok": True, "accepted": n})

    async def post_frame(self, request: web.Request) -> web.Response:
        try:
            msg = P.decode(await request.read())
        except P.BadMessage as e:
            return web.json_response({"ok": False, "error": str(e)}, status=400)
        if msg["type"] != P.FRAME:
            return web.json_response({"ok": False, "error": "expected a frame"}, status=400)
        self._handle(msg, "phone")
        return web.json_response({"ok": True})

    async def get_status(self, request: web.Request) -> web.Response:
        roles: dict[str, int] = {}
        for r in self.clients.values():
            roles[r] = roles.get(r, 0) + 1
        st = self.engine.status()
        if "starts_on" in st or isinstance(st.get("duet"), dict):   # the duet has no phases: it dreams, with or without someone
            st["phase"] = "idle" if st.get("phase") in ("idle", None) else "dreaming"
            st.pop("phase_t", None)
        st.update({"clients": roles, "fps": round(self.fps, 1), "last_frame_ts": self.last_frame_ts,
                   "uptime_s": round(time.monotonic() - self.started),
                   "udp": dict(self.udp_seq), "dropped": self.dropped, "cpu_temp_c": cpu_temp()})
        return web.json_response(st)

    async def get_machine(self, request: web.Request) -> web.Response:
        try:
            m = self.machine.sample()
        except Exception:
            log.exception("machine sample failed")
            return web.json_response({"error": "no sample"}, status=500)
        return web.json_response({**m, "version": VERSION}, headers={"Cache-Control": "no-store"})

    async def get_control(self, request: web.Request) -> web.Response:
        # the three windows Baby chooses from (2026-12-01): /page/a, /page/b, /page/c show each one;
        # "/" shows the chosen one (control command "page", remembered), else the usual page
        name = request.match_info.get("name") or str(getattr(self.engine, "page_choice", "") or "")
        if name and all(c.isalnum() or c in "-_" for c in name) and len(name) <= 12:
            page = CONTROL_PAGE.with_name("control-%s.html" % name)
            if page.exists():
                return web.FileResponse(page, headers={"Cache-Control": "no-store"})
            if request.match_info.get("name"):
                return web.Response(status=404, text="no such page")
        if CONTROL_PAGE.exists():
            return web.FileResponse(CONTROL_PAGE)
        return web.Response(text="Infinite Jest engine running. See /status.")

    # ----------------------------------------------------------- udp
    def on_datagram(self, data: bytes) -> None:
        try:
            msg = P.decode(data)
        except P.BadMessage:
            self.engine.stats["bad"] += 1
            return
        if msg["type"] != P.SENSOR:
            return
        seq = msg["data"].get("seq")
        if isinstance(seq, int):
            if self._last_seq is not None and seq > self._last_seq + 1:
                self.udp_seq["lost"] += seq - self._last_seq - 1
            self._last_seq = seq
        self.udp_seq["received"] += 1
        self._handle(msg, "phone")

    # ----------------------------------------------------------- tcp jpeg
    async def on_jpeg_stream(self, reader: asyncio.StreamReader, writer: asyncio.StreamWriter) -> None:
        peer = writer.get_extra_info("peername")
        log.info("camera stream from %s", peer)
        buf = bytearray()
        try:
            while True:
                chunk = await reader.read(65536)
                if not chunk:
                    break
                buf += chunk
                for jpeg in split_jpegs(buf):
                    try:
                        self.engine.on_jpeg(jpeg)
                    except Exception:
                        plugins.report(log, "jpeg", "engine failed on a camera frame")
                if len(buf) > MAX_JPEG_BUFFER:
                    del buf[:]   # garbage on the line; start over
        except (ConnectionError, asyncio.IncompleteReadError):
            pass
        finally:
            buf.clear()
            writer.close()
            log.info("camera stream %s closed", peer)

    # ----------------------------------------------------------- lifecycle
    async def start(self) -> None:
        net = self.cfg["network"]
        host, port = net.get("host", "0.0.0.0"), int(net.get("port", 8765))
        self._runner = web.AppRunner(self.app(), access_log=None)
        await self._runner.setup()
        await web.TCPSite(self._runner, host, port).start()
        log.info("hub on http://%s:%d  (ws at /ws)", host, port)
        loop = asyncio.get_running_loop()
        if int(net.get("udp_port", 0)):
            hub = self

            class _Udp(asyncio.DatagramProtocol):
                def datagram_received(self, data, addr):  # noqa: N802
                    hub.on_datagram(data)

            self._udp, _ = await loop.create_datagram_endpoint(_Udp, local_addr=(host, int(net["udp_port"])))
            log.info("udp sensors on %d", int(net["udp_port"]))
        if int(net.get("tcp_port", 0)):
            self._tcp = await asyncio.start_server(self.on_jpeg_stream, host, int(net["tcp_port"]))
            log.info("tcp camera stream on %d", int(net["tcp_port"]))

    async def stop(self) -> None:
        for ws in list(self.clients):
            await ws.close()
        if self._udp is not None:
            self._udp.close()
        if self._tcp is not None:
            self._tcp.close()
        if self._runner is not None:
            await self._runner.cleanup()


def _networks(raw) -> list:
    out = []
    for item in raw if isinstance(raw, (list, tuple)) else [raw]:
        try:
            out.append(ipaddress.ip_network(str(item).strip(), strict=False))
        except ValueError:
            log.error("network.privileged_from: %r is not an address or network; ignored", item)
    return out


def _allowed(peer: str | None, nets: list) -> bool:
    try:
        ip = ipaddress.ip_address(peer or "")
    except ValueError:
        return False
    if ip.version == 6 and ip.ipv4_mapped is not None:
        ip = ip.ipv4_mapped
    return any(ip in n for n in nets)


def split_jpegs(buf: bytearray) -> list[bytes]:
    """Pull complete JPEGs (FFD8 ... FFD9) out of the front of buf, in place."""
    out = []
    while True:
        start = buf.find(b"\xff\xd8")
        if start < 0:
            # keep a trailing 0xFF in case the marker is split across reads
            keep = buf[-1:] if buf[-1:] == b"\xff" else b""
            buf[:] = keep
            return out
        end = buf.find(b"\xff\xd9", start + 2)
        if end < 0:
            if start:
                del buf[:start]
            return out
        out.append(bytes(buf[start:end + 2]))
        del buf[:end + 2]
