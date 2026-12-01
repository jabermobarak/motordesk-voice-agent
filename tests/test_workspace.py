import os
import struct
import tempfile
import unittest
import uuid
from concurrent.futures import ThreadPoolExecutor
from unittest.mock import patch

from fastapi.testclient import TestClient

from motordesk import agent, store
from motordesk.app import app
from motordesk.voice import Segmenter


class WorkspaceTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.env = patch.dict(
            os.environ, {"MOTORDESK_DB": self.tmp.name + "/test.db", "LLM_BASE_URL": ""}
        )
        self.env.start()
        self.client = TestClient(app).__enter__()
        self.sid = self.client.post("/api/sessions").json()["id"]

    def tearDown(self):
        self.client.__exit__(None, None, None)
        self.env.stop()
        self.tmp.cleanup()

    def send(self, text, sid=None, key=None):
        return self.client.post(
            f"/api/sessions/{sid or self.sid}/turns",
            json={"request_id": key or str(uuid.uuid4()), "text": text},
        )

    def pending(self, sid):
        r = self.send("Хочу тест-драйв Toyota Camry", sid).json()
        slot = r["state"]["slots"][0]
        self.send(slot, sid)
        return slot

    def test_book_and_read_again(self):
        slot = self.pending(self.sid)
        self.assertIsNone(
            self.client.get("/api/sessions/" + self.sid).json()["booking"]
        )
        self.send("Да, подтверждаю")
        self.assertEqual(
            self.client.get("/api/sessions/" + self.sid).json()["booking"],
            {"car": "camry", "slot": slot},
        )

    def test_concurrent_confirmation(self):
        second = store.new()["id"]
        self.assertEqual(self.pending(self.sid), self.pending(second))
        with ThreadPoolExecutor(max_workers=2) as pool:
            outcomes = list(
                pool.map(
                    lambda sid: store.turn(sid, str(uuid.uuid4()), "Да"),
                    [self.sid, second],
                )
            )
        self.assertEqual(
            sorted(r["turns"][-1]["tool"] for r in outcomes),
            ["book_test_drive", "slot_conflict"],
        )

    def test_cancel_draft(self):
        self.pending(self.sid)
        self.assertEqual(self.send("Не подтверждаю").json()["state"], {"phase": "open"})
        self.assertIsNone(self.send("Да").json()["booking"])

    def test_model_cannot_invent_consent(self):
        self.pending(self.sid)
        with patch.object(
            agent, "choose", return_value=agent.Choice(action="confirm", car="vesta")
        ):
            self.assertIsNone(
                self.send("Наверное, мне нужно подумать").json()["booking"]
            )
            self.assertEqual(self.send("Да").json()["booking"]["car"], "camry")

    def test_request_replay(self):
        k = str(uuid.uuid4())
        self.send("Есть Камри?", key=k)
        self.assertEqual(self.send("Есть Камри?", key=k).json()["rev"], 1)
        self.assertEqual(self.send("Нет", key=k).status_code, 409)

    def test_filters(self):
        self.assertEqual(
            set(self.send("Седаны до 2,3 млн").json()["state"]["matches"]),
            {"k5", "vesta"},
        )
        self.assertEqual(
            self.send("Кроссоверы до 1 млн").json()["state"]["matches"], []
        )

    def test_bad_request(self):
        self.assertEqual(self.send("  ").status_code, 422)
        self.assertEqual(self.send("Каталог", sid=uuid.uuid4().hex).status_code, 404)

    def test_stream_and_stop(self):
        frame = struct.pack("<320h", *([5000] * 320))
        with patch("motordesk.voice.transcribe", return_value="Что есть в наличии?"):
            with self.client.websocket_connect(f"/api/sessions/{self.sid}/audio") as ws:
                for _ in range(10):
                    ws.send_bytes(frame)
                self.assertEqual(ws.receive_json()["type"], "speech_start")
                ws.send_text("stop")
                self.assertEqual(ws.receive_json()["type"], "processing")
                event = ws.receive_json()
                self.assertEqual(event["session"]["turns"][0]["channel"], "voice")
                self.assertEqual(
                    event["session"]["turns"][0]["tool"], "search_inventory"
                )

    def test_bad_frame(self):
        with self.assertRaises(ValueError):
            Segmenter().feed(b"x")

    def test_gate_endpoint(self):
        gate = Segmenter()
        silence = bytes(640)
        self.assertEqual(gate.feed(silence), (False, None))
        self.assertTrue(gate.feed(struct.pack("<320h", *([6000] * 320)))[0])
        for _ in range(29):
            self.assertIsNone(gate.feed(silence)[1])
        self.assertIsNotNone(gate.feed(silence)[1])
        self.assertIsNone(gate.feed(silence)[1])
