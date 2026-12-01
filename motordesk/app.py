import asyncio
import importlib.util
import logging
import os
import time
import uuid
from contextlib import asynccontextmanager
from pathlib import Path
from urllib.parse import urlparse

import httpx
from fastapi import FastAPI, HTTPException, WebSocket, WebSocketDisconnect
from fastapi.responses import Response
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field

from . import store, voice
from .catalog import CARS


@asynccontextmanager
async def lifespan(app):
    store.setup()
    yield


app = FastAPI(title="MotorDesk", lifespan=lifespan)
log = logging.getLogger("uvicorn.error")


class Message(BaseModel):
    request_id: uuid.UUID
    text: str = Field(min_length=1, max_length=1600, pattern=r"\S")


@app.get("/api/config")
def config():
    return dict(
        router=os.getenv("LLM_MODEL", "qwen2.5:7b")
        if os.getenv("LLM_BASE_URL")
        else "Local rules",
        tts="piper" if os.getenv("PIPER_MODEL") else "browser",
        voice=importlib.util.find_spec("faster_whisper") is not None,
        cars=CARS,
    )


@app.post("/api/sessions", status_code=201)
def create_session():
    return store.new()


@app.get("/api/sessions/{sid}")
def get_session(sid: uuid.UUID):
    try:
        return store.snapshot(sid.hex)
    except KeyError:
        raise HTTPException(404, "Session not found") from None


@app.post("/api/sessions/{sid}/turns")
def message(sid: uuid.UUID, msg: Message):
    try:
        return store.turn(sid.hex, str(msg.request_id), msg.text.strip())
    except KeyError:
        raise HTTPException(404, "Session not found") from None
    except store.Conflict as e:
        raise HTTPException(409, str(e)) from e
    except (httpx.HTTPError, ValueError, IndexError, TypeError) as e:
        raise HTTPException(
            502, "The configured agent could not return a valid tool choice"
        ) from e


@app.get("/api/sessions/{sid}/turns/{request}/speech")
def reply_audio(sid: uuid.UUID, request: uuid.UUID):
    if not os.getenv("PIPER_MODEL"):
        raise HTTPException(503, "Set PIPER_MODEL to enable server speech synthesis")
    session = get_session(sid)
    row = next((t for t in session["turns"] if t["request"] == str(request)), None)
    if row is None:
        raise HTTPException(404, "Unknown turn")
    return Response(content=voice.speak(row["reply"]), media_type="audio/wav")


@app.websocket("/api/sessions/{sid}/audio")
async def audio(ws: WebSocket, sid: uuid.UUID):
    origin = ws.headers.get("origin")
    if origin and urlparse(origin).netloc != ws.headers.get("host"):
        return await ws.close(code=1008)
    try:
        await asyncio.to_thread(store.snapshot, sid.hex)
    except KeyError:
        return await ws.close(code=1008)
    await ws.accept()
    gate = voice.Segmenter()
    try:
        while True:
            event = await ws.receive()
            if event["type"] == "websocket.disconnect":
                return
            stopping = event.get("text") == "stop"
            if stopping:
                chunk = gate.flush()
            elif event.get("bytes") is not None:
                try:
                    started, chunk = gate.feed(event["bytes"])
                except ValueError:
                    return await ws.close(code=1003)
                if started:
                    await ws.send_json(dict(type="speech_start"))
            else:
                return await ws.close(code=1003)
            if chunk:
                await ws.send_json(dict(type="processing"))
                start = time.monotonic()
                text = await asyncio.to_thread(voice.transcribe, chunk)
                asr_ms = round((time.monotonic() - start) * 1000)
                if text:
                    snapshot = await asyncio.to_thread(
                        store.turn, sid.hex, str(uuid.uuid4()), text, "voice"
                    )
                    await ws.send_json(
                        dict(type="turn", session=snapshot, asr_ms=asr_ms)
                    )
                else:
                    await ws.send_json(dict(type="empty"))
            if stopping:
                return await ws.close()
    except WebSocketDisconnect:
        pass
    except Exception:
        log.exception("Voice turn failed")
        await ws.send_json(
            dict(
                type="error",
                detail="Voice processing failed. Check the server log and model setup.",
            )
        )
        await ws.close(code=1011)


app.mount(
    "/",
    StaticFiles(directory=Path(__file__).parent / "web", html=True),
    name="workspace",
)
