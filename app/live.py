"""Gemini Live API bridge: browser <-> FastAPI WebSocket <-> Gemini Live.

Browser sends binary PCM16 16 kHz mono frames (or JSON control messages); we relay to Gemini Live and stream back
PCM16 24 kHz audio plus JSON events (transcripts, tool calls, visit results). Tool calls run server-side, so the
API key never reaches the browser."""
from __future__ import annotations

import asyncio
import json
import logging
import os
import time
import uuid
from pathlib import Path

from fastapi import WebSocket, WebSocketDisconnect
from google import genai
from google.genai import types

from . import agents, pipeline, store
from .schemas import MedicationEvent, VisitRecord, Vitals

log = logging.getLogger("carevaani.live")
LIVE_MODEL = os.getenv("LIVE_MODEL", "gemini-4-live")
LIVE_VOICE = os.getenv("LIVE_VOICE", "Kore")
RECORD_DIR = os.getenv("RECORD_DIR")  # set to save session audio (used to make the demo video)

_client: genai.Client | None = None


def client() -> genai.Client:
    global _client
    if _client is None:
        _client = genai.Client(http_options={"api_version": "v1beta"})
    return _client


SUBMIT_TOOL = types.FunctionDeclaration(
    name="submit_visit_report",
    description="Save the attendant's visit report. Call once the report is complete. ALWAYS fill every numeric field that was spoken (bp, sugar, spo2, temperature_f, pulse) and every medicine with its status. Runs the care-plan check, "
                "alerts the nurse if needed and prepares the family update. Returns what to tell the attendant.",
    parameters_json_schema={
        "type": "object",
        "properties": {
            "transcript_original": {"type": "string", "description": "Verbatim report in the attendant's language, in its native script"},
            "transcript_english": {"type": "string", "description": "Faithful English translation"},
            "bp_systolic": {"type": "integer"}, "bp_diastolic": {"type": "integer"},
            "sugar_mg_dl": {"type": "integer"}, "sugar_type": {"type": "string"},
            "temperature_f": {"type": "number", "description": "Fahrenheit; convert from Celsius"},
            "pulse": {"type": "integer"}, "spo2": {"type": "integer"},
            "medications": {"type": "array", "items": {"type": "object", "properties": {
                "name": {"type": "string"},
                "status": {"type": "string", "enum": ["given", "missed", "refused", "delayed", "unknown"]},
                "note": {"type": "string"}}, "required": ["name", "status"]}},
            "meals_and_fluids": {"type": "string"}, "mobility_activity": {"type": "string"},
            "mood_cognition": {"type": "string"},
            "symptoms": {"type": "array", "items": {"type": "string"}, "description": "In English"},
            "incidents": {"type": "array", "items": {"type": "string"}, "description": "Falls, near-falls, bleeding, choking, wandering... in English"},
            "pain_score": {"type": "integer"},
            "attendant_questions": {"type": "array", "items": {"type": "string"}},
        },
        "required": ["transcript_original", "transcript_english"],
    },
)


def _attendant_prompt(p: dict, recorded_note: bool) -> str:
    lang = agents.LANG.get(p["attendant"]["language"], "English")
    meds = "; ".join(f"{m['name']} at {', '.join(m['times']) or 'as needed'}" for m in p["medications"])
    ask = ("This is a RECORDED voice note, nobody can answer questions: do not ask anything, call submit_visit_report "
           "as soon as the note ends.") if recorded_note else (
          "If an important care-plan item is missing (a due medicine or a reading the plan requires), ask ONE short "
          "question before submitting. Otherwise submit right away.")
    return f"""You are CareVaani, a warm, calm voice assistant for home-care attendants in India.
You are talking with {p['attendant']['name']}, the attendant for {p['name']} ({p['age']}, {p['city']}).
Speak {lang} (the attendant may mix in English words). Keep every reply under two short sentences.
Care plan: conditions {', '.join(p['conditions'])}. Medicines: {meds}. Diet: {p['diet']}. Mobility: {p['mobility']}.
Goals: {'; '.join(p['care_goals'])}.
Listen to the visit report. {ask}
When you call submit_visit_report, fill EVERY spoken reading into its numeric field (oxygen -> spo2, fever/temperature -> temperature_f), every medicine with given/missed status, and symptoms in English. transcript_original must be in the attendant's native script (Telugu/Devanagari/Tamil), not romanised.
After the tool returns, say its `say_to_attendant` text in {lang}. If it says the nurse was alerted, tell them clearly.
Never diagnose and never advise changing a medicine or dose; the nurse decides."""


def _nurse_prompt() -> str:
    return f"""You are CareVaani for nurses and care managers. {agents.NURSE_INSTRUCTION}
Today is {store.now():%A %d %B %Y}, Indian time. Answer in the language you are spoken to, in at most three short
sentences, leading with what needs action. Use the tools for every fact. When the nurse says to approve, send,
close or resolve an alert, call resolve_alert with the right alert_id."""


def _record_from_args(a: dict, lang: str) -> VisitRecord:
    return VisitRecord(
        language_detected=lang,
        transcript_original=a.get("transcript_original", ""),
        transcript_english=a.get("transcript_english", ""),
        vitals=Vitals(**{k: a.get(k) for k in ("bp_systolic", "bp_diastolic", "sugar_mg_dl", "sugar_type", "temperature_f", "pulse", "spo2")}),
        medications=[MedicationEvent(**m) for m in a.get("medications") or [] if m.get("name")],
        meals_and_fluids=a.get("meals_and_fluids"), mobility_activity=a.get("mobility_activity"),
        mood_cognition=a.get("mood_cognition"), symptoms=a.get("symptoms") or [], incidents=a.get("incidents") or [],
        pain_score=a.get("pain_score"), attendant_questions=a.get("attendant_questions") or [],
    )


class Recorder:
    """Keeps a timeline of audio in/out so the demo video can be rebuilt with sound."""

    def __init__(self, tag: str):
        self.on = bool(RECORD_DIR)
        self.t0 = time.time()
        self.events: list[dict] = []
        self.tag = tag
        if self.on:
            self.dir = Path(RECORD_DIR) / f"{int(self.t0)}_{tag}"
            self.dir.mkdir(parents=True, exist_ok=True)
            self.fin = open(self.dir / "in_16k.pcm", "wb")
            self.fout = open(self.dir / "out_24k.pcm", "wb")

    def audio(self, kind: str, data: bytes):
        if not self.on:
            return
        f = self.fin if kind == "in" else self.fout
        self.events.append({"t": round(time.time() - self.t0, 3), "kind": kind, "offset": f.tell(), "len": len(data)})
        f.write(data)

    def event(self, e: dict):
        if self.on:
            self.events.append({"t": round(time.time() - self.t0, 3), "kind": "event", "data": e})
            self.flush()

    def flush(self):
        """Write the timeline so far (so a recording survives even if the socket never closes cleanly)."""
        if not self.on:
            return
        try:
            self.fin.flush(); self.fout.flush()
            (self.dir / "timeline.json").write_text(json.dumps({"t0": self.t0, "events": self.events}, ensure_ascii=False), encoding="utf-8")
        except Exception:  # recording is best-effort and must never break a voice session
            log.warning("recorder flush failed", exc_info=True)

    def close(self):
        if self.on:
            self.flush()
            try:
                self.fin.close(); self.fout.close()
            except Exception:
                pass


async def live_session(ws: WebSocket, mode: str, patient_id: str | None, note: bool):
    await ws.accept()
    rec = Recorder(f"{mode}_{patient_id or 'all'}")
    patient = store.PATIENTS.get(patient_id or "")
    if mode == "attendant" and not patient:
        await ws.send_json({"type": "error", "message": "unknown patient"}); await ws.close(); return

    if mode == "attendant":
        tools = [types.Tool(function_declarations=[SUBMIT_TOOL])]
        sys_prompt = _attendant_prompt(patient, note)
    else:
        decls = [types.FunctionDeclaration.from_callable(client=client(), callable=f) for f in agents.NURSE_TOOLS]
        tools = [types.Tool(function_declarations=decls)]
        sys_prompt = _nurse_prompt()

    cfg = types.LiveConnectConfig(
        response_modalities=["AUDIO"], tools=tools, system_instruction=sys_prompt,
        input_audio_transcription={}, output_audio_transcription={},
        speech_config={"voice_config": {"prebuilt_voice_config": {"voice_name": LIVE_VOICE}}},
        realtime_input_config={"automatic_activity_detection": {
            "end_of_speech_sensitivity": "END_SENSITIVITY_LOW", "silence_duration_ms": 1200 if not note else 1500}},
    )
    session_id = uuid.uuid4().hex[:8]

    async def send(e: dict):
        rec.event(e)
        try:
            await ws.send_json(e)
        except Exception:
            pass

    try:
        async with client().aio.live.connect(model=LIVE_MODEL, config=cfg) as session:
            await send({"type": "ready", "session": session_id, "model": LIVE_MODEL, "mode": mode,
                        "patient": patient["name"] if patient else None})

            async def from_browser():
                while True:
                    msg = await ws.receive()
                    if msg.get("type") == "websocket.disconnect":
                        raise WebSocketDisconnect()
                    if msg.get("bytes"):
                        rec.audio("in", msg["bytes"])
                        await session.send_realtime_input(audio=types.Blob(data=msg["bytes"], mime_type="audio/pcm;rate=16000"))
                    elif msg.get("text"):
                        j = json.loads(msg["text"])
                        if j.get("type") == "text":
                            await session.send_client_content(turns={"role": "user", "parts": [{"text": j["text"]}]}, turn_complete=True)
                        elif j.get("type") == "audio_end":
                            await session.send_realtime_input(audio_stream_end=True)
                        elif j.get("type") == "close":
                            return

            async def handle_tool(fc) -> dict:
                args = dict(fc.args or {})
                if fc.name == "submit_visit_report" and patient:
                    await send({"type": "tool_call", "name": fc.name, "args": args})
                    record = _record_from_args(args, patient["attendant"]["language"])
                    result = await pipeline.process(patient["id"], record, source="live-voice")
                    await send({"type": "visit_result", "result": result})
                    say = result["attendant_reply"]
                    if result.get("follow_up_question") and not note:
                        say += " " + result["follow_up_question"]
                    return {"saved": True, "status": result["status"],
                            "nurse_alerted": result["alert"] is not None, "nurse": patient["nurse"],
                            "flags": [f["title"] for f in result["flags"]],
                            "family_update": "held until nurse approves" if result["family_message"]["state"] == "held_for_nurse" else "sent",
                            "say_to_attendant": say}
                fn = {f.__name__: f for f in agents.NURSE_TOOLS}.get(fc.name)
                if not fn:
                    return {"error": f"unknown tool {fc.name}"}
                out = fn(**args)
                await send({"type": "tool_call", "name": fc.name, "args": args, "result": out})
                return out

            async def to_browser():
                while True:
                    async for m in session.receive():
                        sc = m.server_content
                        if sc:
                            if sc.model_turn:
                                for part in sc.model_turn.parts or []:
                                    if part.inline_data and part.inline_data.data:
                                        rec.audio("out", part.inline_data.data)
                                        await ws.send_bytes(part.inline_data.data)
                            if sc.input_transcription and sc.input_transcription.text:
                                await send({"type": "heard", "text": sc.input_transcription.text})
                            if sc.output_transcription and sc.output_transcription.text:
                                await send({"type": "said", "text": sc.output_transcription.text})
                            if sc.interrupted:
                                await send({"type": "interrupted"})
                            if sc.turn_complete:
                                await send({"type": "turn_complete"})
                        if m.tool_call:
                            responses = []
                            for fc in m.tool_call.function_calls:
                                try:
                                    out = await handle_tool(fc)
                                except Exception as e:
                                    log.exception("tool failed")
                                    out = {"error": str(e)[:200]}
                                responses.append(types.FunctionResponse(id=fc.id, name=fc.name, response=out))
                            await session.send_tool_response(function_responses=responses)

            tasks = [asyncio.create_task(from_browser()), asyncio.create_task(to_browser())]
            done, pending = await asyncio.wait(tasks, return_when=asyncio.FIRST_COMPLETED)
            for t in pending:
                t.cancel()
            for t in done:
                if t.exception() and not isinstance(t.exception(), WebSocketDisconnect):
                    raise t.exception()
    except WebSocketDisconnect:
        pass
    except Exception as e:
        log.exception("live session error")
        await send({"type": "error", "message": str(e)[:300]})
    finally:
        rec.close()
        try:
            await ws.close()
        except Exception:
            pass
