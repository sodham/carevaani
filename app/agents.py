"""CareVaani agents, built with Google ADK.

- intake_agent      : free text or an audio note  -> VisitRecord (structured)
- careplan_agent    : VisitRecord + care plan + rule flags -> CareAssessment (flags, follow-up, nurse + family text)
- nurse_agent       : tool-using agent nurses/managers talk to (also exported as `root_agent` for
                      `adk web`, Vertex AI Agent Engine and Gemini Enterprise registration)

Every text agent runs over a model fallback chain so free-tier 429/503s degrade gracefully.
"""
from __future__ import annotations

import asyncio
import json
import logging
import os
import uuid
from functools import lru_cache
from typing import Optional

from google.adk.agents import LlmAgent
from google.adk.runners import InMemoryRunner
from google.genai import types

from . import store
from .schemas import CareAssessment, VisitRecord

log = logging.getLogger("carevaani.agents")

TEXT_MODELS = [m.strip() for m in os.getenv(
    "TEXT_MODELS", "gemini-3.5-flash,gemini-3.5-flash-lite,gemini-3.1-flash-lite,gemini-3.8-flash").split(",") if m.strip()]

MODEL_TIMEOUT = float(os.getenv("MODEL_TIMEOUT", "25"))

LANG = {"te": "Telugu", "hi": "Hindi", "ta": "Tamil", "kn": "Kannada", "en": "English", "mr": "Marathi", "bn": "Bengali"}

SAFETY = (
    "Safety rules you must follow: you support, you never replace, the nurse. Never diagnose. Never tell anyone to "
    "start, stop or change a medicine dose. Every clinical action is a suggestion for the NURSE to confirm. "
    "Never invent a reading that was not reported; if something is missing, say it is missing."
)

INTAKE_INSTRUCTION = f"""You are the CareVaani intake agent for Indian home care.
An attendant has reported a home visit, by voice (audio) or as text, in Telugu, Hindi, Tamil, Kannada, English or a mix.
Extract a faithful structured VisitRecord. Numbers spoken in words ("nooru debbai rendu", "एक सौ चौंतीस") must become digits.
Convert Celsius to Fahrenheit. Match medicine names to the patient's care plan. List in `not_mentioned` the care-plan
items that were due but not reported. {SAFETY}"""

CAREPLAN_INSTRUCTION = f"""You are the CareVaani care-plan agent. You receive JSON with: the patient's care plan,
the structured visit record, and `rule_flags` already raised by deterministic safety rules.
1. Keep every rule flag's meaning; add flags only for risks the rules cannot see in free text
   (e.g. dizziness in a high-fall-risk patient on BP medicine, coughing while eating in a dysphagia patient,
   new confusion with fever or low oxygen, missed physiotherapy, poor food or fluid intake).
2. follow_up_question: ONE short question to the attendant in the attendant's language, about the most important
   missing or unclear item. Null if nothing important is missing.
3. attendant_reply: 1-2 warm sentences in the attendant's language confirming the report is saved and,
   if there is a red flag, that the nurse has been alerted and will call. Give one simple safe instruction
   if appropriate (e.g. "please stay with her and let her sit down"), nothing clinical.
4. nurse_summary: concise English summary for the nurse.
5. family_update in the FAMILY's language: warm and plain. If a red flag is pending, say the nurse is reviewing
   and will call; do not speculate. {SAFETY}"""

NURSE_INSTRUCTION = f"""You are CareVaani for nurses and care managers of a home-care team.
Answer questions about patients, visits, alerts and care plans ONLY from the tools; cite patient names and times.
Reply in the language of the question. Be brief and scannable: lead with what needs action today.
Format: one short line per patient, most urgent first, like "Lakshmi Devi (red, 10 min ago): BP 172/98 and dizziness. Recheck BP, call attendant."
Use **bold** only for patient names. Do not show alert IDs, ISO timestamps or headings unless asked.
When the nurse approves a family update or closes an alert, call resolve_alert. {SAFETY}"""


# ---------------- tools for the nurse agent (also used by the Live nurse session) ----------------

def list_patients() -> dict:
    """List all patients with their conditions, attendant and nurse."""
    return {"patients": [{"id": p["id"], "name": p["name"], "age": p["age"], "city": p["city"],
                          "conditions": p["conditions"], "attendant": p["attendant"]["name"], "nurse": p["nurse"]}
                         for p in store.PATIENTS.values()]}


def get_open_alerts() -> dict:
    """Get all open (unresolved) alerts, most severe first."""
    order = {"red": 0, "amber": 1, "green": 2}
    alerts = sorted([a for a in store.ALERTS if a["state"] == "open"], key=lambda a: (order.get(a["severity"], 3), a["time"]))
    return {"open_alerts": [{"alert_id": a["id"], "patient": store.PATIENTS[a["patient_id"]]["name"], "severity": a["severity"],
                             "time": a["time"], "flags": [f["title"] for f in a["flags"]], "summary": a["nurse_summary"]}
                            for a in alerts]}


def _find_patient(name_or_id: str) -> Optional[dict]:
    q = (name_or_id or "").strip().lower()
    for p in store.PATIENTS.values():
        if q in (p["id"].lower(), p["name"].lower()) or (q and q in p["name"].lower()):
            return p
    return None


def get_patient_visits(patient: str, days: int = 7) -> dict:
    """Get a patient's care plan and visit history for the last `days` days. `patient` is a name or id."""
    p = _find_patient(patient)
    if not p:
        return {"error": f"No patient matching '{patient}'", "patients": [x["name"] for x in store.PATIENTS.values()]}
    visits = store.visits_for(p["id"], days)
    return {"patient": {k: p[k] for k in ("id", "name", "age", "conditions", "medications", "care_goals")},
            "visits": [{"time": v["time"], "status": v["status"], "summary": v.get("nurse_summary") or v["record"].get("transcript_english"),
                        "vitals": v["record"].get("vitals"), "medications": v["record"].get("medications"),
                        "flags": [f["title"] for f in v.get("flags", [])]} for v in visits]}


def get_missed_medications(days: int = 7) -> dict:
    """List every missed or refused medication across all patients in the last `days` days."""
    out = []
    for v in store.visits_for(None, days):
        for m in v["record"].get("medications", []):
            if m.get("status") in ("missed", "refused"):
                out.append({"patient": store.PATIENTS[v["patient_id"]]["name"], "time": v["time"], "medicine": m["name"], "status": m["status"]})
    return {"missed_medications": out}


def resolve_alert(alert_id: str, nurse_note: str = "") -> dict:
    """Close an alert after the nurse has acted. Releases any family update held for nurse review."""
    for a in store.ALERTS:
        if a["id"] == alert_id:
            a["state"] = "resolved"
            a["nurse_note"] = nurse_note
            a["resolved_at"] = store.now().isoformat()
            for m in store.FAMILY_MESSAGES:
                if m.get("alert_id") == alert_id and m["state"] == "held_for_nurse":
                    m["state"] = "sent"
                    m["sent_at"] = store.now().isoformat()
            return {"ok": True, "alert_id": alert_id, "family_update_released": True}
    return {"ok": False, "error": f"alert {alert_id} not found"}


NURSE_TOOLS = [list_patients, get_open_alerts, get_patient_visits, get_missed_medications, resolve_alert]


# ---------------- agent factories ----------------

@lru_cache(maxsize=None)
def _intake(model: str) -> LlmAgent:
    return LlmAgent(name="intake_agent", model=model, instruction=INTAKE_INSTRUCTION, output_schema=VisitRecord,
                    description="Turns an attendant's spoken or typed visit report into a structured visit record.")


@lru_cache(maxsize=None)
def _careplan(model: str) -> LlmAgent:
    return LlmAgent(name="careplan_agent", model=model, instruction=CAREPLAN_INSTRUCTION, output_schema=CareAssessment,
                    description="Checks a visit against the patient's care plan and writes nurse and family updates.")


@lru_cache(maxsize=None)
def _nurse(model: str) -> LlmAgent:
    def instruction(_ctx) -> str:  # dynamic: the agent always knows today's date (IST)
        return NURSE_INSTRUCTION + f" Today is {store.now():%A %d %B %Y, %H:%M} IST."
    return LlmAgent(name="carevaani_nurse_agent", model=model, instruction=instruction, tools=NURSE_TOOLS,
                    description="Answers nurses' and managers' questions about patients, visits and alerts; closes alerts.")


async def _run(factory, parts: list[types.Part]) -> tuple[str, str]:
    """Run an ADK agent over the model chain. Returns (final_text, model_used)."""
    last = None
    for model in TEXT_MODELS:
        agent = factory(model)
        runner = InMemoryRunner(agent=agent, app_name="carevaani")
        try:
            s = await runner.session_service.create_session(app_name="carevaani", user_id="u-" + uuid.uuid4().hex[:6])

            async def go():
                final = ""
                async for ev in runner.run_async(user_id=s.user_id, session_id=s.id,
                                                 new_message=types.Content(role="user", parts=parts)):
                    if ev.content and ev.content.parts:
                        txt = "".join(p.text or "" for p in ev.content.parts if not getattr(p, "thought", False))
                        if txt.strip():
                            final = txt
                return final
            final = await asyncio.wait_for(go(), timeout=MODEL_TIMEOUT)
            if final:
                return final, model
        except (Exception, asyncio.TimeoutError) as e:  # 429 quota / 503 overload / hang -> next model
            last = e
            log.warning("model %s failed: %s", model, str(e)[:160])
    raise RuntimeError(f"all models failed: {last}")


def _json(text: str) -> dict:
    t = text.strip()
    if t.startswith("```"):
        t = t.strip("`")
        t = t[t.find("{"):]
    return json.loads(t[t.find("{"): t.rfind("}") + 1])


def _patient_ctx(p: dict) -> dict:
    return {k: p[k] for k in ("id", "name", "age", "conditions", "allergies", "medications", "diet", "mobility", "thresholds", "care_goals")} | {
        "attendant_language": LANG.get(p["attendant"]["language"], "English"),
        "family_language": LANG.get(p["family"]["language"], "English")}


async def intake(patient: dict, text: str | None = None, audio: bytes | None = None, mime: str = "audio/wav") -> tuple[VisitRecord, str]:
    parts = [types.Part(text="PATIENT CARE PLAN:\n" + json.dumps(_patient_ctx(patient), ensure_ascii=False))]
    if audio:
        parts.append(types.Part(inline_data=types.Blob(data=audio, mime_type=mime)))
        parts.append(types.Part(text="Transcribe and structure the attendant's voice report above."))
    else:
        parts.append(types.Part(text="ATTENDANT REPORT (typed):\n" + (text or "")))
    out, model = await _run(_intake, parts)
    return VisitRecord.model_validate(_json(out)), model


async def assess(patient: dict, record: VisitRecord, rule_flags: list) -> tuple[CareAssessment, str]:
    payload = {"care_plan": _patient_ctx(patient), "visit_record": record.model_dump(),
               "rule_flags": [f.model_dump() for f in rule_flags],
               "attendant_name": patient["attendant"]["name"], "family_name": patient["family"]["name"]}
    out, model = await _run(_careplan, [types.Part(text=json.dumps(payload, ensure_ascii=False))])
    return CareAssessment.model_validate(_json(out)), model


async def ask_nurse_agent(question: str) -> tuple[str, str]:
    return await _run(_nurse, [types.Part(text=question)])


# Exported for `adk web`, Agent Engine and Gemini Enterprise (see carevaani_agent/agent.py).
root_agent = _nurse(TEXT_MODELS[0])
