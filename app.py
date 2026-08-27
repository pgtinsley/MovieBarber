from __future__ import annotations

import os
import secrets
import threading
import uuid
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from flask import Flask, Response, abort, jsonify, render_template, request, send_file

from pipeline import ClipPipeline, DependencyError, PipelineError


BASE_DIR = Path(__file__).resolve().parent
WORK_DIR = Path(os.getenv("MOVIEBARBER_WORK_DIR", BASE_DIR / "work")).resolve()
WORK_DIR.mkdir(parents=True, exist_ok=True)

app = Flask(__name__)
app.config["MAX_CONTENT_LENGTH"] = 1 * 1024 * 1024

pipeline = ClipPipeline(WORK_DIR)
executor = ThreadPoolExecutor(max_workers=2, thread_name_prefix="moviebarber")


@dataclass
class Job:
    id: str
    status: str = "queued"
    stage: str = "Queued"
    progress: int = 0
    result: dict[str, Any] | None = None
    error: str | None = None
    _lock: threading.Lock = field(default_factory=threading.Lock, repr=False)

    def update(self, stage: str, progress: int) -> None:
        with self._lock:
            self.status = "running"
            self.stage = stage
            self.progress = max(0, min(100, progress))

    def public(self) -> dict[str, Any]:
        with self._lock:
            return {
                "id": self.id,
                "status": self.status,
                "stage": self.stage,
                "progress": self.progress,
                "result": self.result,
                "error": self.error,
            }


jobs: dict[str, Job] = {}
jobs_lock = threading.Lock()


@app.before_request
def require_password():
    """Protect hosted instances when MOVIEBARBER_PASSWORD is configured."""
    expected = os.getenv("MOVIEBARBER_PASSWORD")
    if not expected or request.endpoint == "health":
        return None
    provided = (request.authorization.password or "") if request.authorization else ""
    if secrets.compare_digest(provided, expected):
        return None
    return Response(
        "MovieBarber access requires a password.",
        401,
        {"WWW-Authenticate": 'Basic realm="MovieBarber"'},
    )


def get_job(job_id: str) -> Job:
    with jobs_lock:
        job = jobs.get(job_id)
    if not job:
        abort(404, "Unknown job")
    return job


def create_job() -> Job:
    job = Job(id=uuid.uuid4().hex)
    with jobs_lock:
        jobs[job.id] = job
    return job


def finish_job(job: Job, result: dict[str, Any]) -> None:
    with job._lock:
        job.status = "complete"
        job.stage = "Complete"
        job.progress = 100
        job.result = result


def fail_job(job: Job, exc: Exception) -> None:
    with job._lock:
        job.status = "error"
        job.stage = "Stopped"
        job.error = str(exc)


@app.get("/")
def index():
    return render_template("index.html")


@app.get("/api/health")
def health():
    return jsonify(pipeline.health())


@app.post("/api/search")
def search():
    payload = request.get_json(silent=True) or {}
    query = str(payload.get("query", "")).strip()
    if len(query) < 3:
        return jsonify({"error": "Describe the scene using at least 3 characters."}), 400
    if len(query) > 300:
        return jsonify({"error": "Please keep the search under 300 characters."}), 400
    try:
        return jsonify({"results": pipeline.search_youtube(query)})
    except (DependencyError, PipelineError) as exc:
        return jsonify({"error": str(exc)}), 500


def analyze_worker(job: Job, video_url: str, quote: str) -> None:
    try:
        result = pipeline.download_and_locate(
            job.id, video_url, quote, progress=job.update
        )
        finish_job(job, result)
    except Exception as exc:  # worker boundary; surfaced through the job endpoint
        fail_job(job, exc)


@app.post("/api/analyze")
def analyze():
    payload = request.get_json(silent=True) or {}
    video_url = str(payload.get("video_url", "")).strip()
    quote = str(payload.get("quote", "")).strip()
    if not pipeline.is_allowed_youtube_url(video_url):
        return jsonify({"error": "Select a valid YouTube result."}), 400
    if len(quote) < 2 or len(quote) > 500:
        return jsonify({"error": "Enter the spoken quote (2–500 characters)."}), 400

    job = create_job()
    executor.submit(analyze_worker, job, video_url, quote)
    return jsonify({"job_id": job.id}), 202


@app.get("/api/jobs/<job_id>")
def job_status(job_id: str):
    return jsonify(get_job(job_id).public())


def export_worker(
    job: Job,
    source_job_id: str,
    start: float,
    end: float,
    overlay_text: str,
    position: str,
) -> None:
    try:
        result = pipeline.export_clip(
            source_job_id=source_job_id,
            export_job_id=job.id,
            start=start,
            end=end,
            overlay_text=overlay_text,
            position=position,
            progress=job.update,
        )
        finish_job(job, result)
    except Exception as exc:
        fail_job(job, exc)


@app.post("/api/export")
def export():
    payload = request.get_json(silent=True) or {}
    source_job_id = str(payload.get("source_job_id", ""))
    source_job = get_job(source_job_id)
    if source_job.status != "complete":
        return jsonify({"error": "The source clip is not ready."}), 409

    try:
        start = float(payload.get("start"))
        end = float(payload.get("end"))
    except (TypeError, ValueError):
        return jsonify({"error": "Start and end must be valid timestamps."}), 400
    overlay_text = str(payload.get("overlay_text", ""))
    position = str(payload.get("position", "bottom"))
    if start < 0 or end <= start or end - start > 180:
        return jsonify({"error": "Choose a clip between 0 and 180 seconds long."}), 400
    if len(overlay_text) > 600:
        return jsonify({"error": "Overlay text is limited to 600 characters."}), 400
    if position not in {"top", "middle", "bottom"}:
        return jsonify({"error": "Invalid text position."}), 400

    job = create_job()
    executor.submit(
        export_worker,
        job,
        source_job_id,
        start,
        end,
        overlay_text,
        position,
    )
    return jsonify({"job_id": job.id}), 202


def safe_job_file(job_id: str, filename: str) -> Path:
    if not job_id.isalnum() or Path(filename).name != filename:
        abort(404)
    path = (WORK_DIR / job_id / filename).resolve()
    expected_parent = (WORK_DIR / job_id).resolve()
    if path.parent != expected_parent or not path.is_file():
        abort(404)
    return path


@app.get("/media/<job_id>/<filename>")
def media(job_id: str, filename: str):
    path = safe_job_file(job_id, filename)
    return send_file(path, conditional=True)


@app.get("/download/<job_id>/<filename>")
def download(job_id: str, filename: str):
    path = safe_job_file(job_id, filename)
    return send_file(path, as_attachment=True, download_name=filename)


if __name__ == "__main__":
    app.run(
        host=os.getenv("MOVIEBARBER_HOST", "127.0.0.1"),
        port=int(os.getenv("MOVIEBARBER_PORT", "5050")),
        debug=os.getenv("FLASK_DEBUG", "0") == "1",
        threaded=True,
    )
