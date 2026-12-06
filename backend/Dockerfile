FROM python:3.11-slim

WORKDIR /app

RUN apt-get update && apt-get install -y --no-install-recommends \
    gcc libpq-dev && \
    rm -rf /var/lib/apt/lists/*

COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt

# Text-to-speech voices for kiosk sounds (one female, one male), baked into the image
ENV PIPER_VOICE_DIR=/opt/piper-voices
RUN mkdir -p /opt/piper-voices && \
    python -W ignore -m piper_tts.download_voices --download-dir /opt/piper-voices \
        en_US-lessac-medium en_US-ryan-medium && \
    ls -la /opt/piper-voices

COPY . .

EXPOSE 8000

# Use asyncio loop for LXC compatibility
CMD ["sh", "-c", "alembic upgrade head && uvicorn app.main:app --host 0.0.0.0 --port 8000 --loop asyncio"]
