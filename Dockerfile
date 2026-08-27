FROM python:3.12-slim

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    MOVIEBARBER_WORK_DIR=/data/work \
    MOVIEBARBER_WHISPER_MODEL=base.en \
    HF_HOME=/data/models \
    PORT=8080

RUN apt-get update \
    && apt-get install -y --no-install-recommends ffmpeg fonts-dejavu-core nodejs ca-certificates \
    && rm -rf /var/lib/apt/lists/*

WORKDIR /app
COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt

COPY app.py pipeline.py quote_match.py ./
COPY templates ./templates
COPY static ./static

RUN useradd --create-home --uid 10001 moviebarber \
    && mkdir -p /data/work /data/models \
    && chown -R moviebarber:moviebarber /app /data

USER moviebarber
EXPOSE 8080

CMD ["sh", "-c", "gunicorn --workers 1 --threads 4 --timeout 600 --access-logfile - --bind 0.0.0.0:${PORT:-8080} app:app"]
