"""PC Remote - control your PC's mouse and keyboard from your phone's browser.

Run on the PC:   python server.py
Then open the shown address (or scan the QR code) on a phone on the same Wi-Fi.
"""

from __future__ import annotations

import argparse
import asyncio
import io
import json
import logging
import secrets
import socket
import sys
import time
import webbrowser
from pathlib import Path

from aiohttp import WSMsgType, web

log = logging.getLogger("pc-remote")

HERE = Path(__file__).resolve().parent
STATIC = HERE / "static"
CONFIG_FILE = Path.home() / ".pc-remote.json"

MAX_FAILED_ATTEMPTS = 5
LOCKOUT_SECONDS = 60
MAX_TEXT_LEN = 2000

# Names the phone may send for special keys -> pynput Key attribute names.
SPECIAL_KEYS = {
    "esc": "esc", "tab": "tab", "enter": "enter", "backspace": "backspace",
    "delete": "delete", "space": "space", "insert": "insert",
    "up": "up", "down": "down", "left": "left", "right": "right",
    "home": "home", "end": "end", "page_up": "page_up", "page_down": "page_down",
    "caps_lock": "caps_lock", "print_screen": "print_screen", "menu": "menu",
    "ctrl": "ctrl", "alt": "alt", "shift": "shift", "win": "cmd",
    "vol_up": "media_volume_up", "vol_down": "media_volume_down", "mute": "media_volume_mute",
    **{f"f{i}": f"f{i}" for i in range(1, 13)},
}
MODIFIERS = ("ctrl", "alt", "shift", "win")
BUTTONS = ("left", "right", "middle")


# --------------------------------------------------------------------------
# Input controller (real one uses pynput; tests swap in a fake)
# --------------------------------------------------------------------------
class PynputController:
    def __init__(self) -> None:
        if sys.platform == "win32":
            try:  # Accurate cursor positioning on high-DPI (scaled) displays.
                import ctypes
                ctypes.windll.shcore.SetProcessDpiAwareness(2)
            except Exception:
                pass
        from pynput import keyboard, mouse

        self._Key = keyboard.Key
        self._Button = mouse.Button
        self.mouse = mouse.Controller()
        self.keyboard = keyboard.Controller()

    def move(self, dx: int, dy: int) -> None:
        self.mouse.move(dx, dy)

    def button(self, name: str, action: str) -> None:
        btn = getattr(self._Button, name)
        if action == "down":
            self.mouse.press(btn)
        elif action == "up":
            self.mouse.release(btn)
        else:
            self.mouse.click(btn, 2 if action == "double" else 1)

    def scroll(self, dx: float, dy: float) -> None:
        self.mouse.scroll(dx, dy)

    def type_text(self, text: str) -> None:
        self.keyboard.type(text)

    def key(self, key: str, mods: list[str]) -> None:
        k = getattr(self._Key, SPECIAL_KEYS[key]) if key in SPECIAL_KEYS else key
        held = [getattr(self._Key, SPECIAL_KEYS[m]) for m in mods]
        for m in held:
            self.keyboard.press(m)
        try:
            self.keyboard.press(k)
            self.keyboard.release(k)
        finally:
            for m in reversed(held):
                self.keyboard.release(m)

    def release_all(self) -> None:
        for name in BUTTONS:
            try:
                self.mouse.release(getattr(self._Button, name))
            except Exception:
                pass
        for m in MODIFIERS:
            try:
                self.keyboard.release(getattr(self._Key, SPECIAL_KEYS[m]))
            except Exception:
                pass


# --------------------------------------------------------------------------
# Message handling
# --------------------------------------------------------------------------
class Session:
    """Per-connection state: accumulates fractional mouse movement."""

    def __init__(self, ctl) -> None:
        self.ctl = ctl
        self.rx = 0.0
        self.ry = 0.0
        self.pressed: set[str] = set()

    def handle(self, msg: dict) -> None:
        t = msg.get("t")
        if t == "move":
            self.rx += _num(msg.get("dx"))
            self.ry += _num(msg.get("dy"))
            ix, iy = int(self.rx), int(self.ry)
            if ix or iy:
                self.rx -= ix
                self.ry -= iy
                self.ctl.move(ix, iy)
        elif t == "btn":
            b, a = msg.get("b"), msg.get("a")
            if b in BUTTONS and a in ("click", "double", "down", "up"):
                if a == "down":
                    self.pressed.add(b)
                elif a == "up":
                    self.pressed.discard(b)
                self.ctl.button(b, a)
        elif t == "scroll":
            dx, dy = _num(msg.get("dx")), _num(msg.get("dy"))
            if dx or dy:
                self.ctl.scroll(max(-20, min(20, dx)), max(-20, min(20, dy)))
        elif t == "text":
            s = msg.get("s")
            if isinstance(s, str) and 0 < len(s) <= MAX_TEXT_LEN:
                self.ctl.type_text(s)
        elif t == "key":
            k = msg.get("k")
            mods = msg.get("mods") or []
            if not isinstance(mods, list) or any(m not in MODIFIERS for m in mods):
                return
            if isinstance(k, str) and (k in SPECIAL_KEYS or len(k) == 1):
                self.ctl.key(k, list(dict.fromkeys(mods)))

    def close(self) -> None:
        for b in list(self.pressed):
            try:
                self.ctl.button(b, "up")
            except Exception:
                pass
        self.pressed.clear()


def _num(v) -> float:
    if isinstance(v, bool) or not isinstance(v, (int, float)):
        return 0.0
    if v != v or abs(v) > 10000:  # NaN or absurd values
        return 0.0
    return float(v)


# --------------------------------------------------------------------------
# Web app
# --------------------------------------------------------------------------
class Lockout:
    def __init__(self) -> None:
        self.fails: dict[str, list[float]] = {}

    def locked(self, ip: str) -> bool:
        now = time.monotonic()
        recent = [t for t in self.fails.get(ip, []) if now - t < LOCKOUT_SECONDS]
        self.fails[ip] = recent
        return len(recent) >= MAX_FAILED_ATTEMPTS

    def fail(self, ip: str) -> None:
        self.fails.setdefault(ip, []).append(time.monotonic())

    def reset(self, ip: str) -> None:
        self.fails.pop(ip, None)


CTL = web.AppKey("ctl", object)
PIN = web.AppKey("pin", str)
URL = web.AppKey("url", str)
LOCKOUT = web.AppKey("lockout", Lockout)
CLIENTS = web.AppKey("clients", set)


def create_app(ctl, pin: str, url: str = "") -> web.Application:
    app = web.Application()
    app[CTL] = ctl
    app[PIN] = pin
    app[URL] = url
    app[LOCKOUT] = Lockout()
    app[CLIENTS] = set()
    app.router.add_get("/", index)
    app.router.add_get("/ws", websocket)
    app.router.add_get("/connect", connect_page)
    app.router.add_static("/static/", STATIC)
    app.on_shutdown.append(_close_clients)
    return app


async def _close_clients(app: web.Application) -> None:
    for ws in list(app[CLIENTS]):
        await ws.close()


async def index(request: web.Request) -> web.StreamResponse:
    return web.FileResponse(STATIC / "index.html", headers={"Cache-Control": "no-cache"})


async def websocket(request: web.Request) -> web.WebSocketResponse:
    app = request.app
    ip = request.remote or "?"
    ws = web.WebSocketResponse(heartbeat=15, max_msg_size=16 * 1024)
    await ws.prepare(request)

    lockout: Lockout = app[LOCKOUT]
    # First message must be {"t":"auth","pin":"..."}.
    try:
        first = await ws.receive(timeout=10)
    except asyncio.TimeoutError:
        await ws.close()
        return ws
    if lockout.locked(ip):
        await ws.send_json({"t": "auth", "ok": False, "err": "locked"})
        await ws.close()
        return ws
    try:
        hello = json.loads(first.data) if first.type == WSMsgType.TEXT else {}
    except ValueError:
        hello = {}
    given = str(hello.get("pin", "")) if isinstance(hello, dict) else ""
    if not secrets.compare_digest(given.encode(), app[PIN].encode()):
        lockout.fail(ip)
        log.warning("Wrong PIN from %s", ip)
        await ws.send_json({"t": "auth", "ok": False, "err": "pin"})
        await ws.close()
        return ws

    lockout.reset(ip)
    await ws.send_json({"t": "auth", "ok": True, "host": socket.gethostname()})
    log.info("Phone connected: %s", ip)
    app[CLIENTS].add(ws)
    session = Session(app[CTL])
    try:
        async for msg in ws:
            if msg.type != WSMsgType.TEXT:
                continue
            try:
                data = json.loads(msg.data)
            except ValueError:
                continue
            if not isinstance(data, dict):
                continue
            if data.get("t") == "ping":
                await ws.send_json({"t": "pong"})
                continue
            try:
                session.handle(data)
            except Exception:
                log.exception("Failed to handle %r", data)
    finally:
        session.close()
        app[CLIENTS].discard(ws)
        log.info("Phone disconnected: %s", ip)
    return ws


async def connect_page(request: web.Request) -> web.Response:
    """QR code page, only shown on the PC itself (it contains the PIN)."""
    if request.remote not in ("127.0.0.1", "::1"):
        raise web.HTTPForbidden(text="Open this page on the PC itself.")
    url = request.app[URL]
    full = f"{url}/#pin={request.app[PIN]}"
    svg = qr_svg(full)
    html = (STATIC / "connect.html").read_text(encoding="utf-8")
    html = (html.replace("{{QR}}", svg).replace("{{URL}}", url)
                .replace("{{PIN}}", request.app[PIN]))
    return web.Response(text=html, content_type="text/html")


def qr_svg(data: str) -> str:
    try:
        import qrcode
        import qrcode.image.svg
    except ImportError:
        return "<p>(install 'qrcode' to see a QR code)</p>"
    img = qrcode.make(data, image_factory=qrcode.image.svg.SvgPathImage, box_size=12, border=2)
    buf = io.BytesIO()
    img.save(buf)
    svg = buf.getvalue().decode("utf-8")
    return svg[svg.index("<svg"):]


# --------------------------------------------------------------------------
# Startup helpers
# --------------------------------------------------------------------------
def lan_ip() -> str:
    s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    try:
        s.connect(("10.255.255.255", 1))  # no packet is sent; picks the LAN interface
        return s.getsockname()[0]
    except OSError:
        return socket.gethostbyname(socket.gethostname())
    finally:
        s.close()


def load_pin(new: bool) -> str:
    cfg = {}
    try:
        cfg = json.loads(CONFIG_FILE.read_text())
    except (OSError, ValueError):
        pass
    pin = cfg.get("pin")
    if new or not (isinstance(pin, str) and pin.isdigit() and len(pin) == 6):
        pin = f"{secrets.randbelow(10**6):06d}"
        try:
            CONFIG_FILE.write_text(json.dumps({"pin": pin}))
        except OSError:
            log.warning("Could not save PIN to %s", CONFIG_FILE)
    return pin


def print_terminal_qr(data: str) -> None:
    try:
        import qrcode
        qr = qrcode.QRCode(border=1)
        qr.add_data(data)
        qr.print_ascii(invert=True)
    except Exception:
        pass


def main() -> None:
    p = argparse.ArgumentParser(description="Control this PC from your phone's browser.")
    p.add_argument("--port", type=int, default=8765)
    p.add_argument("--new-pin", action="store_true", help="generate a new PIN")
    p.add_argument("--no-browser", action="store_true", help="don't open the QR page")
    args = p.parse_args()

    logging.basicConfig(level=logging.INFO, format="%(asctime)s  %(message)s", datefmt="%H:%M:%S")
    logging.getLogger("aiohttp.access").setLevel(logging.WARNING)

    try:
        ctl = PynputController()
    except Exception as e:
        sys.exit(f"Could not access mouse/keyboard: {e}")

    pin = load_pin(args.new_pin)
    url = f"http://{lan_ip()}:{args.port}"

    print()
    print("  PC Remote is running")
    print("  ----------------------------------------------")
    print(f"  On your phone open:  {url}")
    print(f"  PIN:                 {pin}")
    print("  (phone must be on the same Wi-Fi as this PC)")
    print("  Press Ctrl+C to stop.")
    print()
    print_terminal_qr(f"{url}/#pin={pin}")

    app = create_app(ctl, pin, url)
    if not args.no_browser:
        async def _open(_app):
            asyncio.get_running_loop().call_later(
                0.5, webbrowser.open, f"http://localhost:{args.port}/connect")
        app.on_startup.append(_open)
    web.run_app(app, host="0.0.0.0", port=args.port, print=None)


if __name__ == "__main__":
    main()
