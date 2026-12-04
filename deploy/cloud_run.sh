#!/usr/bin/env bash
# Deploy CareVaani to Cloud Run (run from Cloud Shell or any machine with gcloud).
#   PROJECT=my-project REGION=asia-south1 ./deploy/cloud_run.sh
# One instance on purpose: the prototype keeps demo state in memory. MIN_INSTANCES=0 to scale to zero after judging.
set -euo pipefail
PROJECT=${PROJECT:?set PROJECT}; REGION=${REGION:-asia-south1}; SERVICE=${SERVICE:-carevaani}
gcloud config set project "$PROJECT"
gcloud services enable run.googleapis.com cloudbuild.googleapis.com artifactregistry.googleapis.com secretmanager.googleapis.com
# The Gemini API key lives in Secret Manager, never in the image.
if ! gcloud secrets describe gemini-api-key >/dev/null 2>&1; then
  read -rsp "Gemini API key: " KEY; echo
  printf '%s' "$KEY" | gcloud secrets create gemini-api-key --data-file=-
fi
PN=$(gcloud projects describe "$PROJECT" --format='value(projectNumber)')
gcloud secrets add-iam-policy-binding gemini-api-key --member="serviceAccount:${PN}-compute@developer.gserviceaccount.com" --role=roles/secretmanager.secretAccessor >/dev/null
gcloud run deploy "$SERVICE" --source . --region "$REGION" --allow-unauthenticated \
  --set-secrets GOOGLE_API_KEY=gemini-api-key:latest --set-env-vars GOOGLE_GENAI_USE_VERTEXAI=FALSE \
  --timeout 3600 --session-affinity --min-instances "${MIN_INSTANCES:-1}" --max-instances 1 --memory 1Gi
URL=$(gcloud run services describe "$SERVICE" --region "$REGION" --format='value(status.url)')
gcloud run services update "$SERVICE" --region "$REGION" --update-env-vars PUBLIC_URL="$URL"
echo "CareVaani is live at $URL"
