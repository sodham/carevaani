"""Visit workflow: record -> deterministic rules -> care-plan agent -> nurse alert -> family update.
A red visit holds the family update until a nurse approves it (human in the loop)."""
from __future__ import annotations

import logging
import time

from . import agents, rules, store
from .schemas import CareAssessment, VisitRecord

log = logging.getLogger("carevaani.pipeline")

FALLBACK_REPLY = {
    "te": "రిపోర్ట్ సేవ్ అయింది. ధన్యవాదాలు.",
    "hi": "रिपोर्ट सेव हो गई है। धन्यवाद।",
    "ta": "அறிக்கை சேமிக்கப்பட்டது. நன்றி.",
    "kn": "ವರದಿ ಉಳಿಸಲಾಗಿದೆ. ಧನ್ಯವಾದಗಳು.",
    "en": "The report is saved. Thank you.",
}


def _fallback_assessment(patient: dict, record: VisitRecord, flags: list) -> CareAssessment:
    """Used only if every model is unavailable: template text, rule flags still apply."""
    status = rules.overall(flags)
    titles = "; ".join(f.title for f in flags) or "No issues detected by rules"
    lang = patient["attendant"]["language"]
    fam = (f"Today's visit for {patient['name']} is recorded. "
           + ("The nurse is reviewing today's report and will call you." if status == "red" else "Everything was recorded as planned."))
    return CareAssessment(vitals_from_transcript=record.vitals, overall_status=status, flags=[], follow_up_question=None,
                          attendant_reply=FALLBACK_REPLY.get(lang, FALLBACK_REPLY["en"]),
                          nurse_summary=f"{patient['name']}: {record.transcript_english[:300]} | Rule flags: {titles}",
                          family_update=fam, family_update_english=fam)


async def process(patient_id: str, record: VisitRecord, source: str) -> dict:
    t0 = time.time()
    patient = store.PATIENTS[patient_id]
    rule_flags = rules.check(record, patient)
    try:
        assessment, model = await agents.assess(patient, record, rule_flags)
    except Exception as e:
        log.error("assessment failed, using rules-only fallback: %s", e)
        assessment, model = _fallback_assessment(patient, record, rule_flags), "rules-only"

    # Back-fill readings the voice agent only mentioned in prose, then re-run the deterministic rules on them.
    filled = False
    for k, val in assessment.vitals_from_transcript.model_dump().items():
        if val is not None and getattr(record.vitals, k) is None:
            setattr(record.vitals, k, val); filled = True
    if not record.medications and assessment.medications_from_transcript:
        record.medications = assessment.medications_from_transcript; filled = True
    if filled:
        rule_flags = rules.check(record, patient)
    flags = rules.merge(rule_flags, assessment.flags)
    status = rules.overall(flags)
    visit = store.add_visit({
        "patient_id": patient_id, "source": source, "status": status, "record": record.model_dump(),
        "flags": [f.model_dump() for f in flags], "nurse_summary": assessment.nurse_summary,
        "follow_up_question": assessment.follow_up_question, "attendant_reply": assessment.attendant_reply,
        "model": model,
    })
    alert = None
    if status in ("red", "amber"):
        alert = store.add_alert({
            "patient_id": patient_id, "visit_id": visit["id"], "severity": status,
            "flags": [f.model_dump() for f in flags], "nurse_summary": assessment.nurse_summary,
            "nurse": patient["nurse"],
        })
    fam = store.add_family_message({
        "patient_id": patient_id, "visit_id": visit["id"], "to": patient["family"]["name"],
        "channel": patient["family"]["channel"], "language": patient["family"]["language"],
        "text": assessment.family_update, "text_english": assessment.family_update_english,
        "alert_id": alert["id"] if alert and status == "red" else None,
        "state": "held_for_nurse" if status == "red" else "sent",
    })
    if fam["state"] == "sent":
        fam["sent_at"] = store.now().isoformat()
    return {
        "visit": visit, "alert": alert, "family_message": fam, "status": status,
        "flags": [f.model_dump() for f in flags],
        "follow_up_question": assessment.follow_up_question,
        "follow_up_question_english": assessment.follow_up_question_english,
        "attendant_reply": assessment.attendant_reply,
        "nurse_summary": assessment.nurse_summary,
        "model": model, "seconds": round(time.time() - t0, 1),
    }
