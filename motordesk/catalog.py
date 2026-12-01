import re
from datetime import datetime, timedelta
from zoneinfo import ZoneInfo

MOSCOW = ZoneInfo("Europe/Moscow")
CARS = [
    dict(
        id="camry",
        model="Toyota Camry",
        year=2020,
        km=64200,
        price=2390000,
        body="sedan",
    ),
    dict(id="k5", model="Kia K5", year=2021, km=48300, price=2190000, body="sedan"),
    dict(
        id="tucson",
        model="Hyundai Tucson",
        year=2020,
        km=71200,
        price=2250000,
        body="suv",
    ),
    dict(
        id="tiguan",
        model="Volkswagen Tiguan",
        year=2019,
        km=85400,
        price=2490000,
        body="suv",
    ),
    dict(
        id="vesta", model="Lada Vesta", year=2022, km=32400, price=1190000, body="sedan"
    ),
]
ALIASES = {
    "camry": r"camry|камри|камры|toyota|тойот",
    "k5": r"k\s?5|к\s?5|киа|kia",
    "tucson": r"tucson|тус[сш]?он|hyundai",
    "tiguan": r"tiguan|тигуан|volkswagen",
    "vesta": r"vesta|вест[ау]|lada|лада",
}
BY_ID = {car["id"]: car for car in CARS}


def dayslots(now=None):
    today = (now or datetime.now(MOSCOW)).date()
    return [f"{today + timedelta(days=d)} {h}:00" for d in (1, 2) for h in (11, 15, 18)]


def rub(price):
    return f"{price:,}".replace(",", " ") + " ₽"


def detect_car(text):
    return next(
        (car for car, pattern in ALIASES.items() if re.search(pattern, text, re.I)),
        None,
    )
