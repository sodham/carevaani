#!/usr/bin/env bash
# Register the deployed agent in a Gemini Enterprise app so nurses and managers can use it from Gemini Enterprise.
#   PROJECT=my-project APP_ID=my-gemini-enterprise-app ./deploy/register_gemini_enterprise.sh projects/.../reasoningEngines/123
# Alternative (no Agent Engine): register the A2A endpoint https://<cloud-run-url>/a2a/ from the Gemini Enterprise
# console -> Agents -> Add agent -> "Custom agent via A2A", pasting https://<cloud-run-url>/.well-known/agent-card.json
set -euo pipefail
ENGINE=${1:?reasoning engine resource name}
PROJECT=${PROJECT:?}; APP_ID=${APP_ID:?}; LOC=${LOC:-global}
curl -sS -X POST \
  -H "Authorization: Bearer $(gcloud auth print-access-token)" -H "Content-Type: application/json" -H "X-Goog-User-Project: $PROJECT" \
  "https://discoveryengine.googleapis.com/v1alpha/projects/$PROJECT/locations/$LOC/collections/default_collection/engines/$APP_ID/assistants/default_assistant/agents" \
  -d @- <<JSON
{
  "displayName": "CareVaani",
  "description": "Home-care visit intelligence: open alerts, missed medicines, patient history. Answers from attendants' voice reports.",
  "icon": {"uri": "https://fonts.gstatic.com/s/i/short-term/release/googlesymbols/mic/default/24px.svg"},
  "adk_agent_definition": {
    "tool_settings": {"tool_description": "Ask about home-care patients, visits, missed medicines and open alerts."},
    "provisioned_reasoning_engine": {"reasoning_engine": "$ENGINE"}
  }
}
JSON
echo
