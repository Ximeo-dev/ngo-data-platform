"""Reproducible, entirely fictional provider records for the offline demonstration."""

import calendar
import random
from datetime import date, timedelta

PROGRAMS = (
    ("medicine", "Доступное лечение"),
    ("travel", "Дорога к помощи"),
    ("family", "Поддержка семей"),
)
CHANNELS = (
    ("website", "Сайт фонда"),
    ("email", "Рассылка"),
    ("social", "Социальные сети"),
    ("partners", "Партнёры"),
    ("events", "Мероприятия"),
)
CAMPAIGNS = {
    "medicine": ("Лечение рядом", "Помощь детям"),
    "travel": ("Билеты к врачу", "Вместе в дороге"),
    "family": ("Семья в опоре", "Тёплый дом"),
}
EXPENSE_KINDS = {
    "medicine": ("Оплата обследования", "Оплата курса реабилитации"),
    "travel": ("Проезд к месту лечения", "Проживание в поездке"),
    "family": ("Набор для семьи", "Консультация специалиста"),
}


RECEIVED_SERVICES = {
    "Оплата обследования": "Пройдено обследование",
    "Оплата курса реабилитации": "Завершён курс реабилитации",
    "Проезд к месту лечения": "Состоялась поездка к врачу",
    "Проживание в поездке": "Предоставлено проживание",
    "Набор для семьи": "Семья получила набор",
    "Консультация специалиста": "Состоялась консультация",
}


def processing_fee(amount, channel):
    rate_per_mille = {"website": 29, "email": 29, "social": 25, "partners": 8, "events": 18}[channel]
    return (amount * rate_per_mille + 500) // 1000


def refund_record(original, refund_date):
    return {
        **original,
        "id": "RF-" + original["id"],
        "date": refund_date,
        "kind": "refund",
        "original_id": original["id"],
        "fee": 0,
    }


def payment_record(rng, month, day, number, *, status=None):
    program = rng.choices([p[0] for p in PROGRAMS], weights=[44, 29, 27])[0]
    channel = rng.choices([c[0] for c in CHANNELS], weights=[41, 18, 19, 13, 9])[0]
    amount = rng.choice([250, 300, 450, 500, 700, 900, 1000, 1200, 1500, 2100, 2800, 3500, 5000])
    if channel == "partners":
        amount *= 3
    amount *= 100
    fee = processing_fee(amount, channel)
    status = status or rng.choices(["paid", "pending", "failed"], weights=[94, 3, 3])[0]
    donor = rng.randrange(1, 295)
    recurring = donor % 5 == 0
    return {
        "id": f"RD-{month:02}-{number:04}",
        "date": f"2026-{month:02}-{day:02}",
        "time": f"{rng.randrange(8, 22):02}:{rng.randrange(60):02}",
        "program": program,
        "campaign": rng.choice(CAMPAIGNS[program]),
        "channel": channel,
        "donor": f"D-{donor:04}",
        "amount": amount,
        "fee": fee if status == "paid" else 0,
        "kind": "payment",
        "original_id": None,
        "status": status,
        "recurring": recurring,
    }


def payment_seed():
    rng = random.Random(517308)
    for month in range(1, 10):
        days = calendar.monthrange(2026, month)[1]
        monthly_count = [103, 125, 118, 148, 159, 146, 174, 169, 199][month - 1]
        for number in range(1, monthly_count + 1):
            # Two known candidates are available for the first demonstration correction and refund.
            status = ("pending" if number == 12 else "paid") if month == 9 and number in (12, 14) else None
            payload = payment_record(
                rng, month, 1 + (number - 1) * days // monthly_count, number, status=status
            )
            yield payload
            # A separate refund event belongs to the day of the reversal. Crossing a month boundary
            # leaves the preceding month's gross receipts intact.
            if number % 67 == 0 and payload["status"] == "paid":
                refund_date = date.fromisoformat(payload["date"]) + timedelta(days=3)
                if refund_date < date(2026, 10, 1):
                    yield refund_record(payload, refund_date.isoformat())


def program_seed():
    rng = random.Random(39041)
    for month in range(1, 10):
        for i in range(1, 17 + month):
            program = rng.choice(PROGRAMS)[0]
            expense_date = date(2026, month, rng.randrange(1, 27))
            kind = rng.choice(EXPENSE_KINDS[program])
            expense = {
                "id": f"EX-{month:02}-{i:03}",
                "date": expense_date.isoformat(),
                "program": program,
                "category": kind,
                "amount": rng.randrange(18, 159) * 10000,
            }
            # Independent confirmation can arrive in a later month or still be outstanding.
            receipt_date = expense_date + timedelta(days=rng.randrange(1, 17))
            aid = None
            if (month + i) % 8 and receipt_date < date(2026, 10, 1):
                aid = {
                    "id": f"AH-{month:02}-{i:03}",
                    "date": receipt_date.isoformat(),
                    "program": program,
                    "recipient": f"B-{rng.randrange(1, 91):03}",
                    "expense_id": expense["id"],
                    "result": RECEIVED_SERVICES[kind],
                }
            yield expense, aid
