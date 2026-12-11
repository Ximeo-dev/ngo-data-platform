"""Calendar-based synthetic deliveries that follow the original January–September fixture."""

from datetime import date, datetime, time, timedelta
from itertools import groupby
import random

from .seed import CAMPAIGNS, EXPENSE_KINDS, PROGRAMS, RECEIVED_SERVICES, payment_record, refund_record

HISTORY_START = date(2026, 10, 1)
_CAMPAIGNS = tuple(f"{code}-{i}" for code, names in CAMPAIGNS.items() for i in range(1, len(names) + 1))


def _expense(day):
    rng = random.Random(f"expense:{day}")
    program = rng.choice(PROGRAMS)[0]
    return {"id": f"EX-H{day:%Y%m%d}", "date": day.isoformat(), "program": program,
            "category": rng.choice(EXPENSE_KINDS[program]), "amount": rng.randint(25, 175) * 10000}


def _expense_due(day):
    return day >= HISTORY_START and (day.weekday() < 5 or day.day == 1)


def _records(source, day):
    rng = random.Random(f"calendar-v1:{source}:{day}")
    stamp = day.isoformat()
    if source == "payments":
        # The first charge anchors the day. Later charges and reversals become available at their own hour.
        hours = [0, *sorted(rng.sample(range(7, 22), rng.randint(3, 6)))]
        for idx, hour in enumerate(hours):
            row = payment_record(rng, day.month, day.day, idx, status="paid" if idx == 0 else None)
            row.update(id=f"RD-H{day:%Y%m%d}-{idx+1:02}", date=stamp, time=f"{hour:02}:00")
            yield "payments", row
            if idx == 0 and day.day in (12, 26):
                yield "payments", dict(refund_record(row, stamp), time="22:00")
    elif source == "programs":
        if _expense_due(day):
            yield "expenses", _expense(day)
        previous = day - timedelta(days=2)
        if _expense_due(previous) and previous.day % 8:
            expense = _expense(previous)
            yield "aid", {"id": f"AH-H{previous:%Y%m%d}", "date": stamp, "program": expense["program"],
                          "recipient": f"B-{rng.randint(1, 90):03}", "expense_id": expense["id"],
                          "result": RECEIVED_SERVICES[expense["category"]]}
    elif source == "crm":
        if day.day % 3 == 1:
            yield "crm_events", {"id": f"CRM-H{day:%Y%m%d}", "date": stamp, "campaign_id": rng.choice(_CAMPAIGNS),
                                 "event_type": rng.choice(("Вебинар", "Встреча сообщества", "Благотворительная акция")),
                                 "registrations": rng.randint(8, 48)}
    elif source == "traffic":
        for campaign in _CAMPAIGNS:
            yield "traffic_daily", {"id": f"{day}:{campaign}", "date": stamp,
                                    "campaign_id": campaign, "visits": rng.randint(15, 54)}


def calendar_batches(source, through, after=None):
    """Yield monthly batches within (after, through], in Moscow local time."""
    def rows():
        day = max(HISTORY_START, after.date()) if after else HISTORY_START
        while day <= through.date():
            for kind, row in _records(source, day):
                at = datetime.combine(day, time.fromisoformat(row.get("time", "00:00")), tzinfo=through.tzinfo)
                if at <= through and (after is None or after < at):
                    yield kind, row
            day += timedelta(days=1)
    for _, batch in groupby(rows(), key=lambda item: item[1]["date"][:7]):
        yield list(batch)
