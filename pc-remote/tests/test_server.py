"""Tests for the PC Remote server, using a fake mouse/keyboard controller.

Run:  python -m unittest discover -s tests
"""

import sys
import unittest
from pathlib import Path

from aiohttp.test_utils import TestClient, TestServer

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import server  # noqa: E402

PIN = "123456"


class FakeController:
    def __init__(self):
        self.events = []

    def move(self, dx, dy):
        self.events.append(("move", dx, dy))

    def button(self, name, action):
        self.events.append(("btn", name, action))

    def scroll(self, dx, dy):
        self.events.append(("scroll", dx, dy))

    def type_text(self, text):
        self.events.append(("text", text))

    def key(self, key, mods):
        self.events.append(("key", key, tuple(mods)))


class SessionTests(unittest.TestCase):
    def setUp(self):
        self.ctl = FakeController()
        self.s = server.Session(self.ctl)

    def test_fractional_moves_accumulate(self):
        for _ in range(4):
            self.s.handle({"t": "move", "dx": 0.5, "dy": -0.25})
        self.assertEqual(self.ctl.events, [("move", 1, 0), ("move", 1, -1)])

    def test_rejects_bad_input(self):
        bad = [
            {"t": "btn", "b": "evil", "a": "click"},
            {"t": "key", "k": "notakey"},
            {"t": "key", "k": "a", "mods": ["hyper"]},
            {"t": "text", "s": ""},
            {"t": "text", "s": "x" * 5000},
            {"t": "move", "dx": "5", "dy": True},
            {"t": "unknown"},
        ]
        for m in bad:
            self.s.handle(m)
        self.assertEqual(self.ctl.events, [])

    def test_keys_and_text(self):
        self.s.handle({"t": "key", "k": "c", "mods": ["ctrl", "ctrl"]})
        self.s.handle({"t": "key", "k": "f5"})
        self.s.handle({"t": "text", "s": "வணக்கம் hi"})
        self.assertEqual(self.ctl.events, [
            ("key", "c", ("ctrl",)), ("key", "f5", ()), ("text", "வணக்கம் hi")])

    def test_volume_keys(self):
        for k in ("vol_up", "vol_down", "mute"):
            self.s.handle({"t": "key", "k": k})
        self.assertEqual([e[1] for e in self.ctl.events], ["vol_up", "vol_down", "mute"])

    def test_held_button_released_on_close(self):
        self.s.handle({"t": "btn", "b": "left", "a": "down"})
        self.s.close()
        self.assertEqual(self.ctl.events[-1], ("btn", "left", "up"))


class WebSocketTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.ctl = FakeController()
        self.client = TestClient(TestServer(server.create_app(self.ctl, PIN, "http://x")))
        await self.client.start_server()

    async def asyncTearDown(self):
        await self.client.close()

    async def test_index_served(self):
        r = await self.client.get("/")
        self.assertEqual(r.status, 200)
        self.assertIn("PC Remote", await r.text())

    async def test_wrong_pin_rejected_and_no_input(self):
        ws = await self.client.ws_connect("/ws")
        await ws.send_json({"t": "auth", "pin": "000000"})
        self.assertEqual((await ws.receive_json())["ok"], False)
        await ws.close()
        self.assertEqual(self.ctl.events, [])

    async def test_lockout_after_failures(self):
        for _ in range(server.MAX_FAILED_ATTEMPTS):
            ws = await self.client.ws_connect("/ws")
            await ws.send_json({"t": "auth", "pin": "000000"})
            await ws.receive_json()
            await ws.close()
        ws = await self.client.ws_connect("/ws")
        await ws.send_json({"t": "auth", "pin": PIN})  # even the right PIN is refused now
        self.assertEqual(await ws.receive_json(), {"t": "auth", "ok": False, "err": "locked"})
        await ws.close()

    async def test_authed_session(self):
        ws = await self.client.ws_connect("/ws")
        await ws.send_json({"t": "auth", "pin": PIN})
        self.assertTrue((await ws.receive_json())["ok"])
        await ws.send_json({"t": "move", "dx": 3, "dy": 4})
        await ws.send_json({"t": "btn", "b": "left", "a": "click"})
        await ws.send_json({"t": "ping"})
        self.assertEqual(await ws.receive_json(), {"t": "pong"})
        await ws.close()
        self.assertEqual(self.ctl.events, [("move", 3, 4), ("btn", "left", "click")])

    async def test_connect_page_localhost_only(self):
        r = await self.client.get("/connect")
        self.assertEqual(r.status, 200)  # test client is localhost
        text = await r.text()
        self.assertIn(PIN, text)
        self.assertIn("<svg", text)


if __name__ == "__main__":
    unittest.main()
