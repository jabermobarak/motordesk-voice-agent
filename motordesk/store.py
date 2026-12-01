import json
import os
import sqlite3
import time
import uuid
from contextlib import contextmanager
from datetime import datetime
from pathlib import Path

from . import agent
from .catalog import BY_ID, CARS, MOSCOW, dayslots, rub


@contextmanager
def database():
    path = Path(os.getenv("MOTORDESK_DB", "data/motordesk.sqlite3"))
    path.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(path, timeout=8)
    conn.row_factory = sqlite3.Row
    try:
        with conn:
            yield conn
    finally:
        conn.close()


def setup():
    with database() as conn:
        conn.executescript("""
        PRAGMA journal_mode=WAL;
        CREATE TABLE IF NOT EXISTS sessions(id TEXT PRIMARY KEY, state TEXT NOT NULL, rev INTEGER DEFAULT 0);
        CREATE TABLE IF NOT EXISTS turns(session TEXT, request TEXT, text TEXT, reply TEXT, tool TEXT,
          duration_ms REAL, at TEXT, channel TEXT, PRIMARY KEY(session,request));
        CREATE TABLE IF NOT EXISTS bookings(session TEXT PRIMARY KEY, car TEXT, slot TEXT, UNIQUE(car,slot));
        """)


def new():
    sid = uuid.uuid4().hex
    with database() as conn:
        conn.execute(
            "INSERT INTO sessions(id,state) VALUES (?,?)", (sid, '{"phase":"open"}')
        )
    return snapshot(sid)


def snapshot(sid):
    with database() as conn:
        conn.execute("BEGIN")
        row = conn.execute("SELECT * FROM sessions WHERE id=?", (sid,)).fetchone()
        if not row:
            raise KeyError(sid)
        turns = conn.execute(
            "SELECT * FROM turns WHERE session=? ORDER BY rowid", (sid,)
        ).fetchall()
        booking = conn.execute(
            "SELECT car,slot FROM bookings WHERE session=?", (sid,)
        ).fetchone()
        return dict(
            id=sid,
            state=json.loads(row["state"]),
            rev=row["rev"],
            turns=[dict(t) for t in turns],
            booking=dict(booking) if booking else None,
        )


class Conflict(Exception):
    pass


def free_slots(conn, car):
    occupied = {
        r[0] for r in conn.execute("SELECT slot FROM bookings WHERE car=?", (car,))
    }
    return [s for s in dayslots() if s not in occupied]


def execute(conn, sid, state, c, text):
    phase = state["phase"]
    car = (c.car or state.get("car")) if c.action == "offer_slots" else state.get("car")
    if phase == "booked":
        return (
            "booking_status",
            "Запись уже сохранена. Откройте карточку CRM, чтобы посмотреть детали.",
        )
    if c.action == "cancel":
        state.clear()
        state.update(phase="open")
        return "clear_draft", "Черновик сброшен. Можем подобрать другой автомобиль."
    if c.action == "search_inventory":
        hits = [
            v
            for v in CARS
            if (not c.car or v["id"] == c.car)
            and (not c.budget or v["price"] <= c.budget)
            and (not c.body or v["body"] == c.body)
        ]
        state.clear()
        state.update(phase="browsing", matches=[v["id"] for v in hits])
        if c.budget:
            state["budget"] = c.budget
        if len(hits) == 1:
            state["car"] = hits[0]["id"]
        if not hits:
            return (
                c.action,
                "По этим параметрам автомобилей нет. Изменим бюджет или тип кузова?",
            )
        return c.action, "В наличии: " + ", ".join(
            f"{v['model']} — {rub(v['price'])}" for v in hits
        ) + ". Какую модель хотите посмотреть?"
    if c.action == "offer_slots" and car in BY_ID:
        slots = free_slots(conn, car)
        state.pop("slot", None)
        state.update(phase="selecting", car=car, slots=slots)
        return (
            c.action,
            f"{BY_ID[car]['model']}: выберите дату и время по Москве."
            if slots
            else "Свободных окон пока нет.",
        )
    if (
        c.action == "select_slot"
        and phase == "selecting"
        and c.slot in state.get("slots", [])
    ):
        if c.slot in free_slots(conn, car):
            state.update(phase="confirming", slot=c.slot)
            return (
                c.action,
                f"Тест-драйв {BY_ID[car]['model']} на {c.slot} МСК. Подтверждаете?",
            )
        state["slots"] = free_slots(conn, car)
        return "slot_conflict", "Это время уже занято. Выберите другое окно."
    if (
        c.action == "confirm"
        and phase == "confirming"
        and " ".join(agent.normalize(text).split()) in agent.YES
    ):
        if state["slot"] in free_slots(conn, car):
            conn.execute(
                "INSERT INTO bookings VALUES (?,?,?)", (sid, car, state["slot"])
            )
            state.update(phase="booked")
            state.pop("slots", None)
            return (
                "book_test_drive",
                f"Готово! Тест-драйв {BY_ID[car]['model']} на {state['slot']} МСК записан в CRM.",
            )
        state.update(phase="selecting", slots=free_slots(conn, car))
        state.pop("slot", None)
        return "slot_conflict", "Это время уже занято. Выберите другое окно."
    return "clarify", {
        "selecting": "Выберите полную дату и время из списка.",
        "confirming": "Подтвердите запись словом «да» или отмените её словом «нет».",
    }.get(
        phase,
        "Уточните модель, тип кузова или бюджет. Например: «Какие седаны есть до 2,3 млн?»",
    )


def turn(sid, request, text, channel="text"):
    start = time.monotonic()
    before = snapshot(sid)

    def already_done():
        for item in before["turns"]:
            if item["request"] == request:
                if item["text"] != text:
                    raise Conflict("Request ID reused with different text")
                return True
        return False

    if already_done():
        return before
    state = before["state"]
    choice = agent.choose(text, state, state.get("slots", []))
    with database() as conn:
        conn.execute("BEGIN IMMEDIATE")
        row = conn.execute("SELECT rev FROM sessions WHERE id=?", (sid,)).fetchone()
        if row["rev"] != before["rev"]:
            duplicate = conn.execute(
                "SELECT text FROM turns WHERE session=? AND request=?", (sid, request)
            ).fetchone()
            if not duplicate or duplicate["text"] != text:
                raise Conflict("Conversation changed. Reload and retry.")
        else:
            tool, reply = execute(conn, sid, state, choice, text)
            ms = round((time.monotonic() - start) * 1000, 2)
            stamp = datetime.now(MOSCOW).isoformat(timespec="seconds")
            conn.execute(
                "INSERT INTO turns VALUES (?,?,?,?,?,?,?,?)",
                (sid, request, text, reply, tool, ms, stamp, channel),
            )
            conn.execute(
                "UPDATE sessions SET state=?, rev=rev+1 WHERE id=?",
                (json.dumps(state), sid),
            )
    return snapshot(sid)
