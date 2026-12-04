"""Deploy the CareVaani nurse agent (ADK) to Vertex AI Agent Engine, then register it in Gemini Enterprise.

    pip install "google-cloud-aiplatform[agent_engines,adk]>=1.110"
    python deploy/agent_engine.py --project MY_PROJECT --location us-central1 --bucket gs://MY_STAGING_BUCKET
"""
import argparse
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

p = argparse.ArgumentParser()
p.add_argument("--project", required=True)
p.add_argument("--location", default="us-central1")
p.add_argument("--bucket", required=True)
a = p.parse_args()

import vertexai  # noqa: E402
from vertexai import agent_engines  # noqa: E402
from vertexai.preview.reasoning_engines import AdkApp  # noqa: E402

from app.agents import root_agent  # noqa: E402

vertexai.init(project=a.project, location=a.location, staging_bucket=a.bucket)
remote = agent_engines.create(
    agent_engine=AdkApp(agent=root_agent, enable_tracing=True),
    display_name="CareVaani nurse agent",
    description="Answers nurses' questions about home-care patients, visits, missed medicines and alerts.",
    requirements=["google-adk>=2.16", "google-genai>=3.7", "pydantic>=2"],
    extra_packages=["app"],
)
print("Agent Engine resource:", remote.resource_name)
print("Next: register it in Gemini Enterprise ->  deploy/register_gemini_enterprise.sh", remote.resource_name)
