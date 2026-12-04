FROM python:3.12-slim
ENV PYTHONUNBUFFERED=1 PYTHONIOENCODING=utf-8 PORT=8080
WORKDIR /srv
COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt
COPY app ./app
COPY carevaani_agent ./carevaani_agent
COPY web ./web
# Cloud Run supports WebSockets (used for the Gemini Live voice bridge). Keep one worker: state is in memory for the demo.
CMD exec uvicorn app.main:app --host 0.0.0.0 --port ${PORT} --workers 1 --ws-ping-interval 20 --ws-ping-timeout 60
