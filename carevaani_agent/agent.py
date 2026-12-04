"""ADK entry point. `adk web` (local dev UI), `adk deploy agent_engine` (Vertex AI Agent Engine) and the
Gemini Enterprise registration all use this `root_agent`: the CareVaani nurse agent with its tools."""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from app.agents import root_agent  # noqa: E402,F401
