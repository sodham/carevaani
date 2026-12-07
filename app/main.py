"""CareVaani - voice-first visit agent for home-care attendants. FastAPI entry point."""
from __future__ import annotations

import logging
import os
from pathlib import Path

from dotenv import load_dotenv

load_dotenv(Path(__file__).resolve().parent.parent / ".env")

from fastapi import FastAPI, File, Form, HTTPException, UploadFile, WebSocket  # noqa: E402
from fastapi.responses import FileResponse, JSONResponse  # noqa: E402
from fastapi.staticfiles import StaticFiles  # noqa: E402
from pydantic import BaseModel  # noqa: E402

from . import agents, live, pipeline, store  # noqa: E402

logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s")
WEB = Path(__file__).resolve().parent.parent / "web"
# Render sets RENDER_EXTERNAL_URL; locally fall back to the dev server.
PUBLIC_URL = (os.getenv("PUBLIC_URL") or os.getenv("RENDER_EXTERNAL_URL") or "http://localhost:8765").rstrip("/")


def _build_a2a():
    """Expose the ADK nurse agent over the A2A protocol at /a2a, so Gemini Enterprise can register it."""
    try:
        import json as _json
        import tempfile
        from google.adk.a2a.utils.agent_to_a2a import to_a2a
        card = {
            "name": "carevaani_nurse_agent", "description": "CareVaani nurse agent: answers questions about home-care "
            "patients, visits, missed medicines and open alerts; closes alerts after nurse review. Synthetic demo data.",
            "url": f"{PUBLIC_URL}/a2a/", "version": "1.0.0", "protocolVersion": "0.3.0",
            "capabilities": {"streaming": False}, "defaultInputModes": ["text/plain"], "defaultOutputModes": ["text/plain"],
            "skills": [
                {"id": "open_alerts", "name": "Open alerts", "description": "Which patients need attention now?",
                 "tags": ["alerts", "triage"], "examples": ["Which patients need attention today?"]},
                {"id": "patient_history", "name": "Patient history", "description": "Visits, vitals and medicines for a patient",
                 "tags": ["visits"], "examples": ["How was Ramesh Sharma this week?"]},
                {"id": "missed_meds", "name": "Missed medicines", "description": "Missed or refused doses across patients",
                 "tags": ["medication"], "examples": ["Who missed medicines in the last 3 days?"]},
            ],
        }
        f = tempfile.NamedTemporaryFile("w", suffix=".json", delete=False, encoding="utf-8")
        _json.dump(card, f); f.close()
        return to_a2a(agents.root_agent, agent_card=f.name), card
    except Exception as e:  # A2A is optional; the app works without it
        logging.getLogger("carevaani").warning("A2A disabled: %s", e)
        return None, None


A2A_APP, A2A_CARD = _build_a2a()

from contextlib import asynccontextmanager  # noqa: E402


KEEPALIVE_URL = os.getenv("KEEPALIVE_URL") or os.getenv("RENDER_EXTERNAL_URL")


async def _keepalive():
    """Render's free plan sleeps after 15 min without inbound traffic. Ping our own public URL every 10 min
    (it goes out and back in through Render's proxy, so it counts as traffic). /api/health makes no Gemini calls."""
    import asyncio
    import urllib.request
    url = KEEPALIVE_URL.rstrip("/") + "/api/health"
    while True:
        await asyncio.sleep(600)
        try:
            await asyncio.to_thread(lambda: urllib.request.urlopen(url, timeout=30).read())
        except Exception as e:  # never let the pinger take the app down
            logging.getLogger("keepalive").warning("ping failed: %s", e)


@asynccontextmanager
async def lifespan(_app):
    import asyncio
    pinger = asyncio.create_task(_keepalive()) if KEEPALIVE_URL else None
    try:
        if A2A_APP is not None:
            async with A2A_APP.router.lifespan_context(A2A_APP):
                yield
        else:
            yield
    finally:
        if pinger:
            pinger.cancel()


app = FastAPI(title="CareVaani", version="1.0", lifespan=lifespan)


@app.get("/api/health")
def health():
    return {"ok": True, "live_model": live.LIVE_MODEL, "text_models": agents.TEXT_MODELS}


@app.get("/api/patients")
def patients():
    return {"patients": list(store.PATIENTS.values())}


@app.get("/api/state")
def state():
    """Everything the nurse console and family view need, in one call."""
    return {
        "patients": {p["id"]: {"name": p["name"], "age": p["age"], "city": p["city"], "nurse": p["nurse"],
                               "family": p["family"], "attendant": p["attendant"], "conditions": p["conditions"]}
                     for p in store.PATIENTS.values()},
        "visits": store.visits_for(None, 7),
        "alerts": sorted(store.ALERTS, key=lambda a: a["time"], reverse=True),
        "family_messages": sorted(store.FAMILY_MESSAGES, key=lambda m: m["time"]),
    }


class TextReport(BaseModel):
    patient_id: str
    text: str


@app.post("/api/visit/text")
async def visit_text(body: TextReport):
    p = store.PATIENTS.get(body.patient_id)
    if not p:
        raise HTTPException(404, "unknown patient")
    record, model = await agents.intake(p, text=body.text)
    result = await pipeline.process(p["id"], record, source="typed")
    result["intake_model"] = model
    return result


@app.post("/api/visit/audio")
async def visit_audio(patient_id: str = Form(...), audio: UploadFile = File(...)):
    """Non-streaming fallback: upload a recorded voice note (wav/mp3/ogg)."""
    p = store.PATIENTS.get(patient_id)
    if not p:
        raise HTTPException(404, "unknown patient")
    data = await audio.read()
    record, model = await agents.intake(p, audio=data, mime=audio.content_type or "audio/wav")
    result = await pipeline.process(p["id"], record, source="voice-note")
    result["intake_model"] = model
    return result


class Question(BaseModel):
    question: str


@app.post("/api/nurse/ask")
async def nurse_ask(body: Question):
    answer, model = await agents.ask_nurse_agent(body.question)
    return {"answer": answer, "model": model}


class Resolve(BaseModel):
    note: str = ""


@app.post("/api/alerts/{alert_id}/resolve")
def resolve(alert_id: str, body: Resolve):
    out = agents.resolve_alert(alert_id, body.note)
    if not out.get("ok"):
        raise HTTPException(404, out.get("error"))
    return out


@app.post("/api/reset")
def reset():
    store.reset()
    return {"ok": True}


@app.websocket("/ws/live")
async def ws_live(ws: WebSocket, mode: str = "attendant", patient_id: str | None = None, note: int = 0):
    await live.live_session(ws, mode, patient_id, bool(note))


@app.get("/.well-known/agent-card.json")
def agent_card():
    """A2A agent card (also served by the A2A app at /a2a/.well-known/agent-card.json)."""
    if not A2A_CARD:
        raise HTTPException(404, "A2A not enabled")
    return JSONResponse(A2A_CARD)


if A2A_APP is not None:
    app.mount("/a2a", A2A_APP)

for name in ("attendant", "nurse", "family", "demo"):
    def _page(name=name):
        return FileResponse(WEB / f"{name}.html")
    app.add_api_route(f"/{name}", _page, methods=["GET"], include_in_schema=False)

app.mount("/", StaticFiles(directory=WEB, html=True), name="web")
