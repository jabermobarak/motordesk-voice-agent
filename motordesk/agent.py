"""One bounded tool choice per turn. Only the server can commit an appointment."""

import json
import os
import re
from typing import Literal

import httpx
from pydantic import BaseModel, ConfigDict, Field

from .catalog import BY_ID, detect_car


class Choice(BaseModel):
    model_config = ConfigDict(extra="forbid")
    action: Literal[
        "search_inventory", "offer_slots", "select_slot", "confirm", "cancel", "clarify"
    ]
    car: str | None = None
    budget: int | None = Field(default=None, gt=0)
    body: Literal["sedan", "suv"] | None = None
    slot: str | None = None


YES = {
    "да",
    "подтверждаю",
    "да подтверждаю",
    "yes",
    "confirm",
    "yes confirm",
    "записывайте",
}
NO = {
    "нет",
    "отмена",
    "отменить",
    "не подтверждаю",
    "нет не подтверждаю",
    "cancel",
    "no",
}


def normalize(text):
    return " ".join(re.sub(r"[^\w\s]", " ", text.lower()).split())


def inventory_filters(msg):
    amount = re.search(
        r"(?:до|under|below|бюджет)\s*([\d][\d ]*(?:[.,]\d+)?)\s*(миллион\w*|млн|million|тыс\w*|[mk]\b)?",
        msg,
    )
    budget = None
    if amount:
        unit = (amount[2] or "").lower()
        scale = 1000000 if unit.startswith(("м", "m")) else 1000 if unit else 1
        budget = int(float(amount[1].replace(" ", "").replace(",", ".")) * scale)
    body = (
        "suv"
        if re.search(r"suv|кроссовер", msg)
        else "sedan"
        if re.search(r"sedan|седан", msg)
        else None
    )
    return budget, body


def local_choice(text, state, slots):
    msg = text.lower()
    plain = " ".join(normalize(text).split())
    if plain in NO:
        return Choice(action="cancel")
    if plain in YES:
        return Choice(action="confirm")
    car = detect_car(msg)
    if state.get("phase") == "selecting" and not car:
        for slot in slots:
            if slot in msg:
                return Choice(action="select_slot", slot=slot)
        match = re.search(r"(?<!\d)(11|15|18)(?::00)?(?!\d)", msg)
        if match:
            candidates = [s for s in slots if s.endswith(match[1] + ":00")]
            if len(candidates) == 1:
                return Choice(action="select_slot", slot=candidates[0])
            return Choice(action="clarify")
    if re.search(r"тест.?драйв|запис|test.drive|book|слот", msg):
        return Choice(action="offer_slots", car=car)
    budget, body = inventory_filters(msg)
    if (
        car
        or budget
        or body
        or re.search(r"наличии|каталог|inventory|available|автомобил|машин", msg)
    ):
        return Choice(
            action="search_inventory", car=car, budget=budget or None, body=body
        )
    return Choice(action="clarify")


def choose(text, state, slots):
    if not os.getenv("LLM_BASE_URL"):
        return local_choice(text, state, slots)
    # Exact decisions and displayed appointment buttons have deterministic semantics.
    if normalize(text) in YES | NO or text in slots:
        return local_choice(text, state, slots)
    car_arg = {
        "type": "string",
        "enum": list(BY_ID),
        "description": "Only if explicitly named in the current request.",
    }
    specs = [
        (
            "search_inventory",
            "Find cars by stated constraints or list the catalog.",
            {
                "car": car_arg,
                "budget": {
                    "type": "integer",
                    "minimum": 1,
                    "description": "Explicit maximum price in RUB.",
                },
                "body": {
                    "type": "string",
                    "enum": ["sedan", "suv"],
                    "description": "Only if stated. Кроссовер means suv.",
                },
            },
        ),
        (
            "offer_slots",
            "Start test-drive scheduling for a named car, or the car already in context.",
            {"car": car_arg},
        ),
        (
            "select_slot",
            "Select an exact unambiguous displayed appointment time.",
            {"slot": {"type": "string"}},
        ),
        ("clarify", "Ask a question if the request is unrelated or ambiguous.", {}),
    ]
    tools = [
        {
            "type": "function",
            "function": {
                "name": name,
                "description": desc,
                "parameters": {
                    "type": "object",
                    "properties": props,
                    "additionalProperties": False,
                    "required": ["slot"] if name == "select_slot" else [],
                },
            },
        }
        for name, desc, props in specs
    ]
    payload = {
        "model": os.getenv("LLM_MODEL", "qwen2.5:7b"),
        "temperature": 0,
        "max_tokens": 128,
        "messages": [
            {
                "role": "system",
                "content": "You are the tool router for a Russian used-car dealer. "
                "Call exactly one tool. Omit every optional argument not explicitly stated in the current message. "
                "Test-drive requests use offer_slots. Common transliterations: Камри=camry, Киа=k5, "
                "Тигуан=tiguan, Тусон=tucson, Веста=vesta. Наличие means inventory. "
                "If two dates fit a time, clarify. Weather and unrelated questions use clarify.",
            },
            {
                "role": "user",
                "content": json.dumps(
                    {
                        "request": text,
                        "context": state,
                        "cars": {k: v["model"] for k, v in BY_ID.items()},
                        "available_slots": slots,
                    },
                    ensure_ascii=False,
                ),
            },
        ],
        "tools": tools,
        "tool_choice": "required",
    }
    key = os.getenv("LLM_API_KEY")
    result = httpx.post(
        os.environ["LLM_BASE_URL"].rstrip("/") + "/chat/completions",
        headers={"Authorization": f"Bearer {key}"} if key else {},
        json=payload,
        timeout=30,
    )
    result.raise_for_status()
    choices = result.json().get("choices", [])
    calls = choices[0].get("message", {}).get("tool_calls", []) if choices else []
    if len(calls) != 1:
        return Choice(action="clarify")
    tool = calls[0].get("function", {})
    if not isinstance(tool.get("arguments"), str) or not isinstance(
        tool.get("name"), str
    ):
        raise ValueError("Malformed tool response")
    args = json.loads(tool["arguments"])
    allowed = {name: props for name, _, props in specs}
    if (
        tool["name"] not in allowed
        or not isinstance(args, dict)
        or not args.keys() <= allowed[tool["name"]].keys()
    ):
        raise ValueError("Invalid tool or arguments")
    decision = Choice.model_validate({"action": tool["name"], **args})
    # Ground factual filters in customer wording before querying the CRM.
    if decision.action == "search_inventory":
        budget, body = inventory_filters(text.lower())
        return Choice(
            action=decision.action,
            car=detect_car(text),
            budget=budget or None,
            body=body,
        )
    if decision.action == "offer_slots":
        return Choice(action=decision.action, car=detect_car(text))
    if decision.action == "select_slot":
        picked = local_choice(text, state, slots)
        return picked if picked.action == "select_slot" else Choice(action="clarify")
    return decision
