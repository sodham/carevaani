"""Tiny in-memory store (seeded with synthetic history). In production this is BigQuery/Firestore."""
from __future__ import annotations

import json
import threading
import uuid
from datetime import datetime, timedelta, timezone
from pathlib import Path

IST = timezone(timedelta(hours=5, minutes=30))
DATA = Path(__file__).parent / "data"
_lock = threading.Lock()

PATIENTS = {p["id"]: p for p in json.loads((DATA / "patients.json").read_text(encoding="utf-8"))["patients"]}
VISITS: list[dict] = []
ALERTS: list[dict] = []
FAMILY_MESSAGES: list[dict] = []


def now() -> datetime:
    return datetime.now(IST)


def _seed():
    """A few days of synthetic visit history so the nurse agent has something to answer from."""
    base = now().replace(hour=9, minute=10, second=0, microsecond=0)
    seed = [
        ("P001", 3, "green", {"bp_systolic": 142, "bp_diastolic": 86, "sugar_mg_dl": 138, "sugar_type": "fasting"},
         [("Metformin 500 mg", "given"), ("Amlodipine 5 mg", "given")], [], "Ate 2 idli, walked 10 minutes with walker."),
        ("P001", 2, "amber", {"bp_systolic": 150, "bp_diastolic": 92, "sugar_mg_dl": 196, "sugar_type": "fasting"},
         [("Metformin 500 mg", "given"), ("Amlodipine 5 mg", "given"), ("Calcium + Vit D3", "missed")], ["Mild knee pain"],
         "Skipped afternoon calcium, slept most of the afternoon."),
        ("P001", 1, "green", {"bp_systolic": 138, "bp_diastolic": 84, "sugar_mg_dl": 142, "sugar_type": "fasting"},
         [("Metformin 500 mg", "given"), ("Amlodipine 5 mg", "given")], [], "Good appetite, two walks done."),
        ("P002", 3, "green", {"bp_systolic": 132, "bp_diastolic": 80, "pulse": 78},
         [("Apixaban 2.5 mg (blood thinner)", "given"), ("Pantoprazole 40 mg", "given")], [], "Physio done twice, ate minced khichdi."),
        ("P002", 2, "red", {"bp_systolic": 128, "bp_diastolic": 78, "pulse": 84},
         [("Apixaban 2.5 mg (blood thinner)", "missed")], ["Coughing while drinking water"],
         "Evening blood thinner missed because medicine box was empty. Coughed during lunch."),
        ("P002", 1, "green", {"bp_systolic": 130, "bp_diastolic": 82, "pulse": 76},
         [("Apixaban 2.5 mg (blood thinner)", "given"), ("Atorvastatin 20 mg", "given")], [], "Refill delivered. Sat upright after meals."),
        ("P003", 2, "amber", {"spo2": 91, "temperature_f": 99.1, "pulse": 96},
         [("Tiotropium inhaler", "given"), ("Levothyroxine 50 mcg", "given")], ["Breathless after bath"],
         "Needed salbutamol once after bath. Slightly confused about the day in the evening."),
        ("P003", 1, "green", {"spo2": 94, "temperature_f": 98.4, "pulse": 88},
         [("Tiotropium inhaler", "given"), ("Levothyroxine 50 mcg", "given")], [], "Comfortable, did crossword with attendant."),
    ]
    for pid, days_ago, status, vitals, meds, symptoms, note in seed:
        ts = base - timedelta(days=days_ago)
        VISITS.append({
            "id": "V" + uuid.uuid4().hex[:8], "patient_id": pid, "time": ts.isoformat(), "source": "seed",
            "status": status,
            "record": {"language_detected": PATIENTS[pid]["attendant"]["language"], "transcript_original": "",
                       "transcript_english": note, "vitals": vitals,
                       "medications": [{"name": n, "status": s} for n, s in meds],
                       "symptoms": symptoms, "incidents": [], "not_mentioned": []},
            "nurse_summary": note, "flags": [],
        })


_seed()


def add_visit(visit: dict) -> dict:
    with _lock:
        visit.setdefault("id", "V" + uuid.uuid4().hex[:8])
        visit.setdefault("time", now().isoformat())
        VISITS.append(visit)
    return visit


def add_alert(alert: dict) -> dict:
    with _lock:
        alert.setdefault("id", "A" + uuid.uuid4().hex[:8])
        alert.setdefault("time", now().isoformat())
        alert.setdefault("state", "open")
        ALERTS.append(alert)
    return alert


def add_family_message(msg: dict) -> dict:
    with _lock:
        msg.setdefault("id", "F" + uuid.uuid4().hex[:8])
        msg.setdefault("time", now().isoformat())
        FAMILY_MESSAGES.append(msg)
    return msg


def visits_for(patient_id: str | None = None, days: int = 7) -> list[dict]:
    cutoff = now() - timedelta(days=days)
    out = [v for v in VISITS if (patient_id is None or v["patient_id"] == patient_id)
           and datetime.fromisoformat(v["time"]) >= cutoff]
    return sorted(out, key=lambda v: v["time"], reverse=True)


def reset():
    with _lock:
        VISITS.clear(); ALERTS.clear(); FAMILY_MESSAGES.clear()
        _seed()
