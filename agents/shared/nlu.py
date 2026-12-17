"""Deterministic language understanding used by the local reasoner (and to validate model output)."""
from __future__ import annotations

import re
from datetime import date, timedelta

DEPT_WORDS = [
    ("dermatology", r"skin|derma|rash|acne|eczema|itch|mole|hair loss"),
    ("cardiology", r"heart|cardio|palpitation|blood pressure|bp\b"),
    ("orthopaedics", r"ortho|bone|joint|knee|back pain|spine|fracture|sprain|twist\w*|ankle|wrist|hip|shoulder"),
    ("paediatrics", r"child|kid|baby|paediatric|pediatric|son|daughter"),
    ("ent", r"\bent\b|ear|nose|throat|sinus|hearing|tonsil"),
    ("gynaecology", r"gyna|gyne|women|pregnan|period|menstrua"),
    ("neurology", r"neuro|headache|migraine|nerve|numb|dizz|seizure history|tremor|shak(y|ing) hands"),
    ("general_medicine", r"general|physician|gp\b|fever|cough|cold|diabetes|check-?up|family doctor"),
]
WEEKDAYS = ["monday", "tuesday", "wednesday", "thursday", "friday", "saturday", "sunday"]
MONTHS = ["jan", "feb", "mar", "apr", "may", "jun", "jul", "aug", "sep", "oct", "nov", "dec"]


def department(text: str) -> str | None:
    t = (text or "").lower()
    for dep, rx in DEPT_WORDS:
        if re.search(rx, t):
            return dep
    return None


def when(text: str, today: date | None = None) -> date | None:
    t = (text or "").lower()
    today = today or date.today()
    if "day after tomorrow" in t:
        return today + timedelta(days=2)
    if "tomorrow" in t:
        return today + timedelta(days=1)
    if "today" in t or "this evening" in t:
        return today
    m = re.search(r"(\d{4})-(\d{2})-(\d{2})", t)
    if m:
        return date(int(m[1]), int(m[2]), int(m[3]))
    m = re.search(r"\b(\d{1,2})(st|nd|rd|th)?\s+(" + "|".join(MONTHS) + r")\w*", t) or \
        re.search(r"\b(" + "|".join(MONTHS) + r")\w*\s+(\d{1,2})", t)
    if m:
        g = m.groups()
        day, mon = (int(g[0]), g[2]) if g[0].isdigit() else (int(g[1]), g[0])
        d = date(today.year, MONTHS.index(mon[:3]) + 1, day)
        return d if d >= today else date(today.year + 1, d.month, d.day)
    for i, w in enumerate(WEEKDAYS):
        if re.search(rf"\b(next |this |on )?{w}\b", t):
            delta = (i - today.weekday()) % 7 or 7
            return today + timedelta(days=delta)
    if "next week" in t:
        return today + timedelta(days=7 - today.weekday())
    return None


def time_window(text: str) -> tuple[str, str] | None:
    t = (text or "").lower()
    m = re.search(r"\b(?:at|around|about)\s*(\d{1,2})(?::(\d{2}))?\s*(am|pm)?", t)
    if m:
        h = int(m[1]) + (12 if m[3] == "pm" and int(m[1]) < 12 else 0)
        if not m[3] and h < 8:
            h += 12
        mm = int(m[2] or 0)
        return f"{h:02d}:{mm:02d}", f"{min(h + 1, 23):02d}:{mm:02d}"
    if "morning" in t:
        return "08:00", "12:00"
    if "afternoon" in t:
        return "12:00", "17:00"
    if "evening" in t:
        return "15:00", "20:00"
    return None


def intent(text: str) -> str:
    t = (text or "").lower()
    if re.search(r"\b(cancel|call off|drop)\b", t):
        return "cancel"
    if re.search(r"\b(reschedul|move|change|shift|postpone|another time|different time)\w*", t):
        return "reschedule"
    if re.search(r"\b(what|which|should|can) .{0,20}\b(bring|carry|wear|need to bring)\b", t):
        return "faq"
    if re.search(r"\b(my appointments?|upcoming|when is my|list)\b|\b(what|which|any) (appointments?|visits?|bookings?)\b.{0,20}\b(i have|booked|do i)\b"
                 r"|\bdo i have (any )?(appointments?|visits?|bookings?)\b", t):
        return "list"
    if re.search(r"\b(book|appointment|see a|need a|want a|consult|visit|slot|doctor)\b", t) or department(t):
        if not re.search(r"\b(visiting hours|where is|timings?|parking|how do i|what time|(when|can) (can )?i visit|visit (the )?(icu|ward|patient))\b", t):
            return "book"
    return "faq"


def choice(text: str, n: int) -> int | None:
    """Which proposed option the user picked (0-based), if any."""
    t = (text or "").lower().strip()
    if re.search(r"\b(no|neither|none|not those|other)\b", t):
        return None
    for i, w in enumerate(["first", "second", "third"]):
        if w in t and i < n:
            return i
    m = re.search(r"\b(option )?([1-3])\b", t)
    if m and int(m[2]) <= n:
        return int(m[2]) - 1
    if re.search(r"\b(yes|ok|okay|sure|confirm|book it|go ahead|that one|please do)\b", t) and n == 1:
        return 0
    return None


def is_yes(text: str) -> bool:
    return bool(re.search(r"\b(yes|yeah|yep|confirm|go ahead|sure|ok|okay|please do|do it)\b", (text or "").lower()))
