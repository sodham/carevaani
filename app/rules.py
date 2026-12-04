"""Deterministic safety rules. These run in plain code, outside the model, so a red flag on a
vital sign or a missed blood thinner can never be "talked away" by the LLM."""
from __future__ import annotations

from typing import List

from .schemas import Flag, VisitRecord

RED_INCIDENT_WORDS = ["fall", "fell", "slipped", "head", "unconscious", "faint", "bleed", "blood in", "black stool",
                      "chok", "chest pain", "breathless", "can't breathe", "seizure", "wander", "confus"]


def check(record: VisitRecord, patient: dict) -> List[Flag]:
    t = patient.get("thresholds", {})
    v = record.vitals
    flags: List[Flag] = []

    def add(sev, title, evidence, link, action):
        flags.append(Flag(severity=sev, title=title, evidence=evidence, care_plan_link=link, suggested_action=action))

    if v.bp_systolic is not None:
        if v.bp_systolic >= t.get("bp_systolic_high", 999) or (v.bp_diastolic or 0) >= t.get("bp_diastolic_high", 999):
            add("red", "Blood pressure above care-plan limit", f"BP {v.bp_systolic}/{v.bp_diastolic or '?'} mmHg",
                f"Limit {t.get('bp_systolic_high')}/{t.get('bp_diastolic_high')}",
                "Nurse to call attendant, recheck BP after 15 min rest, review with doctor if still high.")
        elif v.bp_systolic <= t.get("bp_systolic_low", -1):
            add("red", "Low blood pressure", f"BP {v.bp_systolic}/{v.bp_diastolic or '?'} mmHg",
                f"Lower limit {t.get('bp_systolic_low')}", "Nurse to check for dizziness/fall risk; recheck lying and sitting.")
    if v.sugar_mg_dl is not None:
        if v.sugar_mg_dl >= t.get("sugar_high", 9999):
            add("red", "High blood sugar", f"Sugar {v.sugar_mg_dl} mg/dL ({v.sugar_type or 'type not stated'})",
                f"Limit {t.get('sugar_high')}", "Nurse to confirm reading and review diet/medication adherence with doctor.")
        elif v.sugar_mg_dl <= t.get("sugar_low", -1):
            add("red", "Low blood sugar (hypoglycaemia risk)", f"Sugar {v.sugar_mg_dl} mg/dL",
                f"Lower limit {t.get('sugar_low')}", "Nurse to call now: give fast sugar per protocol and recheck in 15 min.")
    if v.temperature_f is not None and v.temperature_f >= t.get("temp_high_f", 999):
        add("amber", "Fever", f"Temperature {v.temperature_f} F", f"Limit {t.get('temp_high_f')} F",
            "Nurse to review for infection signs; recheck temperature in 4 hours.")
    if v.spo2 is not None and v.spo2 < t.get("spo2_low", 0):
        add("red", "Low oxygen saturation", f"SpO2 {v.spo2}%", f"Lower limit {t.get('spo2_low')}%",
            "Nurse to call now; follow COPD/oxygen action plan, escalate to doctor if not improving.")
    if v.pulse is not None and (v.pulse >= t.get("pulse_high", 999) or v.pulse <= t.get("pulse_low", -1)):
        add("amber", "Pulse outside range", f"Pulse {v.pulse}/min", f"Range {t.get('pulse_low')}-{t.get('pulse_high')}",
            "Nurse to recheck pulse at rest.")

    for m in record.medications:
        if m.status in ("missed", "refused"):
            critical = any(k in m.name.lower() for k in ("apixaban", "thinner", "warfarin", "insulin", "levothyrox"))
            add("red" if critical else "amber", f"Medication {m.status}: {m.name}", m.note or f"{m.name} reported {m.status}",
                "Medication schedule", "Nurse to advise on the missed dose. Attendant must not double the next dose.")

    for inc in record.incidents:
        low = inc.lower()
        if any(w in low for w in RED_INCIDENT_WORDS):
            add("red", "Incident reported", inc, "Safety / fall-risk plan",
                "Nurse to call attendant now and decide on a visit or doctor review.")
    return flags


TOPICS = {
    "bp": ("blood pressure", " bp", "bp ", "hypertens", "hypotens"),
    "sugar": ("sugar", "glucose", "glyc"),
    "oxygen": ("oxygen", "spo2", "spo₂", "saturation", "hypox"),
    "fever": ("fever", "temperature", "pyrex"),
    "pulse": ("pulse", "heart rate", "tachy", "brady"),
}


def _topic(f: Flag) -> str | None:
    t = " " + f.title.lower() + " "
    for topic, words in TOPICS.items():
        if any(w in t for w in words):
            return topic
    if t.strip().startswith("medication"):
        return "med:" + t.split(":", 1)[-1].strip()[:12]
    return None


def merge(rule_flags: List[Flag], model_flags: List[Flag]) -> List[Flag]:
    """Rule flags always survive. A model flag is dropped if a rule flag already covers the same topic
    (e.g. rule 'Low oxygen saturation' vs model 'Low SpO2 (89%)'); otherwise it is added."""
    seen_titles = {f.title.lower() for f in rule_flags}
    seen_topics = {_topic(f) for f in rule_flags} - {None}
    out = list(rule_flags)
    for f in model_flags:
        tp = _topic(f)
        if f.title.lower() in seen_titles or (tp and tp in seen_topics and not tp.startswith("med:")):
            continue
        if tp and tp.startswith("med:") and any((_topic(r) or "").startswith("med:") and tp[4:9] in r.title.lower() for r in rule_flags):
            continue
        out.append(f)
        seen_titles.add(f.title.lower())
    order = {"red": 0, "amber": 1, "green": 2}
    return sorted(out, key=lambda f: order.get(f.severity, 3))


def overall(flags: List[Flag]) -> str:
    if any(f.severity == "red" for f in flags):
        return "red"
    if any(f.severity == "amber" for f in flags):
        return "amber"
    return "green"
