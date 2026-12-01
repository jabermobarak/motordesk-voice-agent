"""Decode synthetic Russian WAVs through the application's WebSocket handler."""

import argparse
import json
import os
import random
import re
import struct
import tempfile
import uuid
import wave
from pathlib import Path
from unittest.mock import patch

from fastapi.testclient import TestClient

from motordesk.app import app

CASES = [
    ("ru-0.wav", "Покажите автомобили в наличии.", "search_inventory", 0),
    ("ru-1.wav", "Хочу записаться на тест-драйв.", "offer_slots", 0),
    ("ru-2.wav", "Меня интересуют седаны.", "search_inventory", 0),
    ("ru-0.wav", "Покажите автомобили в наличии.", "search_inventory", 450),
    ("inventory-ru.wav", "Покажите автомобили в наличии.", "search_inventory", 0),
]


def words(text):
    return re.findall(r"[а-яёa-z0-9]+", text.lower().replace("ё", "е"))


def errors(ref, hyp):
    row = list(range(len(hyp) + 1))
    for i, token in enumerate(ref, 1):
        next_row = [i]
        for j, other in enumerate(hyp, 1):
            next_row.append(
                min(row[j] + 1, next_row[-1] + 1, row[j - 1] + (token != other))
            )
        row = next_row
    return row[-1]


def measure(client, name, reference, expected, noise):
    sid = client.post("/api/sessions").json()["id"]
    client.post(
        f"/api/sessions/{sid}/turns",
        json={"text": "Toyota Camry", "request_id": str(uuid.uuid4())},
    )
    with wave.open(str(Path(__file__).with_name("audio") / name)) as f:
        pcm = f.readframes(f.getnframes())
    if noise:
        rng = random.Random(27)
        vals = struct.unpack(f"<{len(pcm) // 2}h", pcm)
        pcm = struct.pack(
            f"<{len(vals)}h",
            *(max(-32768, min(32767, round(v + rng.gauss(0, noise)))) for v in vals),
        )
    pcm += bytes(-len(pcm) % 640)
    with client.websocket_connect(f"/api/sessions/{sid}/audio") as ws:
        for i in range(0, len(pcm), 640):
            ws.send_bytes(pcm[i : i + 640])
        ws.send_text("stop")
        while True:
            event = ws.receive()
            if event["type"] == "websocket.close":
                raise RuntimeError("Audio closed before transcription")
            msg = json.loads(event["text"])
            if msg["type"] == "error":
                raise RuntimeError(msg["detail"])
            if msg["type"] == "turn":
                break
    turn = msg["session"]["turns"][-1]
    return dict(
        file=name,
        noise_pcm_std=noise,
        reference=reference,
        transcript=turn["text"],
        expected=expected,
        tool=turn["tool"],
        asr_ms=msg["asr_ms"],
        edits=errors(words(reference), words(turn["text"])),
        words=len(words(reference)),
    )


if __name__ == "__main__":
    p = argparse.ArgumentParser()
    p.add_argument("--out", type=Path)
    args = p.parse_args()
    with (
        tempfile.TemporaryDirectory() as tmp,
        patch.dict(os.environ, {"MOTORDESK_DB": tmp + "/voice.db"}),
        TestClient(app) as client,
    ):
        rows = [measure(client, *case) for case in CASES]
    result = dict(
        whisper=os.getenv("WHISPER_MODEL", "small"),
        router=os.getenv("LLM_MODEL", "local rules"),
        tool_matches=sum(r["tool"] == r["expected"] for r in rows),
        total=len(rows),
        word_error_rate=sum(r["edits"] for r in rows) / sum(r["words"] for r in rows),
        cases=rows,
    )
    print(json.dumps(result, ensure_ascii=False, indent=2))
    if args.out:
        args.out.write_text(json.dumps(result, indent=2, ensure_ascii=False) + "\n")
