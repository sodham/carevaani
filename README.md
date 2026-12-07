# CareVaani: a voice-first visit agent for home-care attendants

> **Build with Google Gemini (YourStory × Google Cloud × Hack2skill)** · Team **VoxForge AI** · Problem statement **PS 02: Voice-Driven Agentic Workflow Automation**

Home-care attendants in India look after millions of elderly patients, but most of them cannot type long English forms.
So visit notes are skipped, written late, or passed on by phone. Nurses then find out about a high BP, a missed
blood thinner or a near-fall hours later.

**CareVaani lets the attendant just talk.** They speak a 60-second visit update in Telugu, Hindi, Tamil or English, the
way they normally speak. A Gemini Live voice agent listens and asks one follow-up if something important is missing.
It turns the update into a structured visit record and checks it against the patient's care plan. It then **alerts the nurse within seconds**.
It also writes a warm update for the family in *their* language. **The nurse approves every clinical step**, and a family update
about a red flag is held until the nurse approves it.

| | |
|---|---|
| **Live demo** | **https://carevaani-live.onrender.com** (hosted on Render, always on) · demo wall at [`/demo`](https://carevaani-live.onrender.com/demo). The link in our submission (visit-another-alpha-bread.trycloudflare.com) was a temporary tunnel from a laptop and went down on 5 Dec; this is the same app. |
| **Demo video** | [CareVaani demo (2 min, Google Drive)](https://drive.google.com/file/d/1__9Z4nVaC_TdYNq_2KPbyGhHtBwfA0xV/view?usp=sharing) |
| **Data** | 100% synthetic patients, families and staff |

## What you can try

Start at the **home page** (`/`): what CareVaani does, a 60-second guided tour, links to every screen, the demo video
and a **Reset demo data** button (all visitors share one in-memory demo).

1. **Attendant app** (`/attendant`): pick a patient, tap the mic and speak, or press **▶ Play a sample voice note** (a simulated
   attendant speaking Telugu/Hindi/Tamil). CareVaani answers by voice in the same language and shows the structured record,
   the flags and whether the nurse was alerted.
2. **Nurse console** (`/nurse`): live alert queue with evidence and suggested actions. **Approve & send family update**
   is the human-in-the-loop gate. **Ask CareVaani** by voice (Gemini Live with tools) or by text (ADK agent with tools):
   *"Which patients need attention today?"*, *"Who missed medicines this week?"*, *"Approve Lakshmi's family update."*
3. **Family view** (`/family`): a WhatsApp-style feed in the family's language. Updates appear only after the nurse approves.
4. **Demo wall** (`/demo`): all three side by side.

## How it works

```mermaid
flowchart LR
  A[Attendant speaks<br/>Telugu / Hindi / Tamil] -- PCM16 audio over WebSocket --> B[FastAPI on Cloud Run<br/>Live bridge]
  B <-- bidirectional audio + tool calls --> L[Gemini Live API<br/>gemini-4-live]
  L -- submit_visit_report() --> P[Visit workflow]
  P --> R[Deterministic safety rules<br/>vitals limits, critical meds, incidents]
  P --> C[ADK care-plan agent<br/>Gemini 3.5 Flash, structured output]
  R & C --> M[Merge flags<br/>rules always win]
  M --> N[Nurse alert queue]
  M --> F[Family update<br/>held if red]
  N -- nurse approves --> F
  Q[Nurse / manager<br/>voice or text] --> NA[ADK nurse agent + tools<br/>also exposed via A2A]
  NA --> GE[Gemini Enterprise<br/>registered agent]
```

* **Gemini Live API** (`gemini-4-live`, native audio): real-time, interruptible voice in Indian languages, with input/output
  transcription and **function calling** (`submit_visit_report` for attendants; `get_open_alerts`, `get_patient_visits`,
  `get_missed_medications`, `resolve_alert` for nurses). The API key stays on the server and the browser only talks to the bridge.
* **Google ADK** agents (`app/agents.py`):
  * `intake_agent`: typed text or an audio note becomes a `VisitRecord` (structured output).
  * `careplan_agent`: visit + care plan + rule flags becomes a `CareAssessment` (flags, follow-up question, nurse summary, family update in the family's language).
  * `carevaani_nurse_agent`: a tool-using agent for nurses and managers, exported as `root_agent`.
* **Safety by design**:
  * Vital-sign limits, critical medicines (blood thinners, thyroid, insulin) and incidents (falls, bleeding, choking, confusion) are checked by **plain code** in `app/rules.py`, so the model can never talk a red flag away.
  * Readings the voice model only mentioned in prose are back-filled from the care-plan agent and re-checked by the rules.
  * The model never diagnoses or changes doses; it only suggests actions for the nurse to confirm.
  * Red-flag family updates are held for nurse approval.
* **Resilient on the free tier**: every text agent runs over a model fallback chain (3.5 Flash → 3.5 Flash Lite → 3.1 Flash Lite → 3.8 Flash), with a per-model timeout. If all of them fail, rules-only templates still produce the alert.

### Gemini Enterprise

The nurse agent is the piece nurses and care managers use from **Gemini Enterprise**. There are two registration paths, both in this repo:

1. **A2A**: the app serves the ADK agent over the Agent2Agent protocol at `/a2a/`, with its card at
   `/.well-known/agent-card.json`. In the Gemini Enterprise console choose *Agents → Add agent → Custom agent via A2A* and paste the card URL.
2. **Agent Engine**: `python deploy/agent_engine.py --project … --bucket gs://…` deploys `carevaani_agent.root_agent` to
   Vertex AI Agent Engine. `deploy/register_gemini_enterprise.sh <reasoningEngine>` then registers it in your Gemini Enterprise app.

## Run locally

```bash
python -m venv .venv && . .venv/bin/activate        # Windows: .venv\Scripts\activate
pip install -r requirements.txt
echo "GOOGLE_API_KEY=your-gemini-api-key" > .env      # from https://aistudio.google.com/apikey
uvicorn app.main:app --port 8765
# open http://localhost:8765/demo
adk web                                              # optional: ADK dev UI for the nurse agent (carevaani_agent/)
python tests_ws_client.py P001                       # smoke test: streams the Telugu sample through Gemini Live
```

Environment: `LIVE_MODEL` (default `gemini-4-live`), `TEXT_MODELS` (fallback chain), `MODEL_TIMEOUT` (s), `PUBLIC_URL` (for the A2A card).

## Deploy to Cloud Run

```bash
PROJECT=your-project REGION=asia-south1 ./deploy/cloud_run.sh
```
The script stores the Gemini key in **Secret Manager**, deploys from source with WebSocket-friendly settings, and prints the URL.

## Deploy to Render (free; this is what the live demo runs on)

Open `https://render.com/deploy?repo=https://github.com/sodham/carevaani` and paste a Gemini API key when asked.
`render.yaml` builds the same Dockerfile in Render's US region (the Gemini API refused calls from its Singapore region).
The app pings its own public URL every 10 minutes (`KEEPALIVE_URL`, defaults to Render's `RENDER_EXTERNAL_URL`) so the free instance doesn't sleep.

## Repo map

| Path | What |
|---|---|
| `app/live.py` | Gemini Live bridge (WebSocket proxy, tool execution, optional audio recorder) |
| `app/agents.py` | ADK agents, model fallback chain, nurse tools |
| `app/pipeline.py` | Visit workflow: rules, care-plan agent, alerts, family message |
| `app/rules.py` | Deterministic safety checks and flag merging |
| `app/schemas.py` | Structured outputs (`VisitRecord`, `CareAssessment`) |
| `app/data/patients.json` | Synthetic care plans |
| `web/` | Attendant PWA, nurse console, family view, demo wall, voice client (`web/js/live.js`) |
| `carevaani_agent/` | ADK package (`adk web`, Agent Engine, Gemini Enterprise) |
| `deploy/` | Cloud Run, Agent Engine and Gemini Enterprise scripts |

## Responsible AI notes

* All data is synthetic. The sample voice notes are synthesised voices (`tools_make_samples.py`).
* CareVaani is decision *support*: it documents, flags and routes; the nurse decides.
* Production would add: consent capture, PHI storage in a regional Google Cloud project (BigQuery/Firestore with CMEK),
  audit logs, and a WhatsApp Business API sender for the family channel.

## Team VoxForge AI
Maddileti Reddy (lead) · Prakash Rungta · Suresh Pyla
