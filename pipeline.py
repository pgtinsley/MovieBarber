from __future__ import annotations

import json
import os
import re
import shutil
import subprocess
import threading
from pathlib import Path
from typing import Callable
from urllib.parse import parse_qs, urlparse

from quote_match import TimedWord, find_quote_matches


Progress = Callable[[str, int], None]


class PipelineError(RuntimeError):
    pass


class DependencyError(PipelineError):
    pass


def _format_duration(seconds: int | float | None) -> str:
    if seconds is None:
        return ""
    seconds = int(seconds)
    hours, remainder = divmod(seconds, 3600)
    minutes, secs = divmod(remainder, 60)
    return f"{hours}:{minutes:02d}:{secs:02d}" if hours else f"{minutes}:{secs:02d}"


class ClipPipeline:
    def __init__(self, work_dir: Path):
        self.work_dir = work_dir
        self._model = None
        self._model_lock = threading.Lock()

    def health(self) -> dict:
        try:
            import yt_dlp  # noqa: F401

            yt_dlp_python = True
        except ImportError:
            yt_dlp_python = False
        try:
            import faster_whisper  # noqa: F401

            whisper = True
        except ImportError:
            whisper = False
        try:
            import PIL  # noqa: F401

            pillow = True
        except ImportError:
            pillow = False
        return {
            "ffmpeg": bool(shutil.which("ffmpeg")),
            "ffprobe": bool(shutil.which("ffprobe")),
            "yt_dlp": yt_dlp_python,
            "whisper": whisper,
            "pillow": pillow,
            "ready": bool(
                shutil.which("ffmpeg") and yt_dlp_python and whisper and pillow
            ),
            "model": os.getenv("MOVIEBARBER_WHISPER_MODEL", "small.en"),
        }

    @staticmethod
    def is_allowed_youtube_url(value: str) -> bool:
        try:
            parsed = urlparse(value)
        except ValueError:
            return False
        host = (parsed.hostname or "").lower()
        if host in {"youtu.be", "www.youtu.be"}:
            video_id = parsed.path.strip("/").split("/")[0]
        elif host in {"youtube.com", "www.youtube.com", "m.youtube.com"}:
            if parsed.path == "/watch":
                video_id = parse_qs(parsed.query).get("v", [""])[0]
            elif parsed.path.startswith(("/shorts/", "/embed/")):
                video_id = parsed.path.split("/")[2]
            else:
                return False
        else:
            return False
        return bool(re.fullmatch(r"[A-Za-z0-9_-]{6,20}", video_id))

    @staticmethod
    def _yt_dlp():
        try:
            import yt_dlp
        except ImportError as exc:
            raise DependencyError(
                "yt-dlp is not installed. Run: python -m pip install -r requirements.txt"
            ) from exc
        return yt_dlp

    def search_youtube(self, query: str, limit: int = 8) -> list[dict]:
        yt_dlp = self._yt_dlp()
        options = {
            "quiet": True,
            "no_warnings": True,
            "skip_download": True,
            "extract_flat": "in_playlist",
            "playlistend": limit,
        }
        try:
            with yt_dlp.YoutubeDL(options) as ydl:
                data = ydl.extract_info(f"ytsearch{limit}:{query}", download=False)
        except Exception as exc:
            raise PipelineError(f"YouTube search failed: {exc}") from exc

        results = []
        for item in data.get("entries", []) if data else []:
            if not item:
                continue
            video_id = item.get("id")
            if not video_id:
                continue
            thumbnail = item.get("thumbnail")
            if not thumbnail and item.get("thumbnails"):
                thumbnail = item["thumbnails"][-1].get("url")
            results.append(
                {
                    "id": video_id,
                    "title": item.get("title") or "Untitled video",
                    "channel": item.get("channel") or item.get("uploader") or "YouTube",
                    "duration": item.get("duration"),
                    "duration_text": _format_duration(item.get("duration")),
                    "thumbnail": thumbnail
                    or f"https://i.ytimg.com/vi/{video_id}/hqdefault.jpg",
                    "url": f"https://www.youtube.com/watch?v={video_id}",
                }
            )
        if not results:
            raise PipelineError("No YouTube results were found. Try a shorter search.")
        return results

    def _run(self, args: list[str], error_label: str) -> subprocess.CompletedProcess:
        try:
            return subprocess.run(
                args,
                check=True,
                text=True,
                stdout=subprocess.PIPE,
                stderr=subprocess.PIPE,
            )
        except FileNotFoundError as exc:
            raise DependencyError(f"{args[0]} was not found on PATH.") from exc
        except subprocess.CalledProcessError as exc:
            detail = (exc.stderr or exc.stdout or "").strip().splitlines()
            message = detail[-1] if detail else "unknown error"
            raise PipelineError(f"{error_label}: {message}") from exc

    def _download(self, job_dir: Path, video_url: str) -> tuple[Path, dict]:
        yt_dlp = self._yt_dlp()
        output_template = str(job_dir / "source.%(ext)s")
        options = {
            "format": "bv*[height<=1080]+ba/b[height<=1080]/b",
            "merge_output_format": "mp4",
            "outtmpl": output_template,
            "noplaylist": True,
            "quiet": True,
            "no_warnings": True,
        }
        try:
            with yt_dlp.YoutubeDL(options) as ydl:
                info = ydl.extract_info(video_url, download=True)
                prepared = Path(ydl.prepare_filename(info))
        except Exception as exc:
            raise PipelineError(f"Download failed: {exc}") from exc

        candidates = sorted(job_dir.glob("source.*"))
        source = next(
            (p for p in candidates if p.suffix.lower() in {".mp4", ".mkv", ".webm", ".mov"}),
            prepared,
        )
        if not source.exists():
            raise PipelineError("yt-dlp finished, but the downloaded video was not found.")
        return source, info

    def _get_model(self):
        with self._model_lock:
            if self._model is None:
                try:
                    from faster_whisper import WhisperModel
                except ImportError as exc:
                    raise DependencyError(
                        "faster-whisper is not installed. Run: python -m pip install -r requirements.txt"
                    ) from exc
                model_name = os.getenv("MOVIEBARBER_WHISPER_MODEL", "small.en")
                device = os.getenv("MOVIEBARBER_WHISPER_DEVICE", "cpu")
                compute_type = os.getenv("MOVIEBARBER_WHISPER_COMPUTE", "int8")
                self._model = WhisperModel(
                    model_name, device=device, compute_type=compute_type
                )
            return self._model

    def _transcribe(self, source: Path) -> tuple[list[TimedWord], str]:
        model = self._get_model()
        segments, _info = model.transcribe(
            str(source),
            language=os.getenv("MOVIEBARBER_LANGUAGE", "en"),
            word_timestamps=True,
            vad_filter=True,
            beam_size=5,
        )
        words: list[TimedWord] = []
        full_text: list[str] = []
        for segment in segments:
            full_text.append(segment.text.strip())
            for word in segment.words or []:
                if word.start is not None and word.end is not None:
                    words.append(TimedWord(word.word.strip(), word.start, word.end))
        return words, " ".join(full_text).strip()

    def _probe_duration(self, source: Path) -> float:
        result = self._run(
            [
                "ffprobe",
                "-v",
                "error",
                "-show_entries",
                "format=duration",
                "-of",
                "json",
                str(source),
            ],
            "Could not inspect the video",
        )
        return float(json.loads(result.stdout)["format"]["duration"])

    def _probe_dimensions(self, source: Path) -> tuple[int, int]:
        result = self._run(
            [
                "ffprobe",
                "-v",
                "error",
                "-select_streams",
                "v:0",
                "-show_entries",
                "stream=width,height",
                "-of",
                "json",
                str(source),
            ],
            "Could not inspect the video dimensions",
        )
        streams = json.loads(result.stdout).get("streams", [])
        if not streams:
            raise PipelineError("The downloaded source has no video stream.")
        return int(streams[0]["width"]), int(streams[0]["height"])

    def download_and_locate(
        self, job_id: str, video_url: str, quote: str, progress: Progress
    ) -> dict:
        if not shutil.which("ffmpeg") or not shutil.which("ffprobe"):
            raise DependencyError("FFmpeg and ffprobe must be installed and available on PATH.")
        job_dir = self.work_dir / job_id
        job_dir.mkdir(parents=True, exist_ok=False)

        progress("Downloading the selected YouTube video", 8)
        source, info = self._download(job_dir, video_url)
        progress("Loading speech recognition model", 38)
        duration = self._probe_duration(source)
        max_minutes = int(os.getenv("MOVIEBARBER_MAX_MINUTES", "45"))
        if duration > max_minutes * 60:
            raise PipelineError(
                f"This video is longer than the {max_minutes}-minute safety limit. Choose a shorter clip."
            )

        progress("Transcribing dialogue with word timestamps", 48)
        words, transcript = self._transcribe(source)
        progress("Matching the requested quote", 90)
        matches = find_quote_matches(words, quote, limit=3)
        if not matches:
            raise PipelineError("No spoken words were detected in this video.")

        # Give the user a little visual context around each spoken match.
        for match in matches:
            match["suggested_start"] = round(max(0, match["start"] - 1.25), 3)
            match["suggested_end"] = round(min(duration, match["end"] + 1.5), 3)

        transcript_path = job_dir / "transcript.txt"
        transcript_path.write_text(transcript, encoding="utf-8")
        return {
            "source_job_id": job_id,
            "source_url": f"/media/{job_id}/{source.name}",
            "source_filename": source.name,
            "title": info.get("title") or "Selected clip",
            "duration": round(duration, 3),
            "matches": matches,
        }

    @staticmethod
    def _font_path() -> str | None:
        configured = os.getenv("MOVIEBARBER_FONT")
        candidates = [
            configured,
            "/System/Library/Fonts/Supplemental/Arial Bold.ttf",
            "/System/Library/Fonts/Helvetica.ttc",
            "/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf",
            "/usr/share/fonts/truetype/liberation2/LiberationSans-Bold.ttf",
        ]
        return next((path for path in candidates if path and Path(path).is_file()), None)

    def _write_caption_png(
        self, path: Path, text: str, width: int, height: int, position: str
    ) -> None:
        try:
            from PIL import Image, ImageDraw, ImageFont
        except ImportError as exc:
            raise DependencyError(
                "Pillow is not installed. Run: python -m pip install -r requirements.txt"
            ) from exc

        font_size = max(26, min(72, int(width * 0.041)))
        font_path = self._font_path()
        font = (
            ImageFont.truetype(font_path, font_size)
            if font_path
            else ImageFont.load_default(size=font_size)
        )
        image = Image.new("RGBA", (width, height), (0, 0, 0, 0))
        draw = ImageDraw.Draw(image)
        max_text_width = int(width * 0.82)

        # Preserve deliberate new lines, while wrapping each paragraph to the frame.
        wrapped_lines: list[str] = []
        for paragraph in text.splitlines() or [text]:
            words = paragraph.split()
            if not words:
                wrapped_lines.append("")
                continue
            current = words[0]
            for word in words[1:]:
                candidate = f"{current} {word}"
                if draw.textbbox((0, 0), candidate, font=font, stroke_width=2)[2] <= max_text_width:
                    current = candidate
                else:
                    wrapped_lines.append(current)
                    current = word
            wrapped_lines.append(current)
        wrapped = "\n".join(wrapped_lines[:6])
        bbox = draw.multiline_textbbox(
            (0, 0), wrapped, font=font, spacing=int(font_size * 0.28), align="center", stroke_width=2
        )
        text_width, text_height = bbox[2] - bbox[0], bbox[3] - bbox[1]
        x = (width - text_width) // 2
        if position == "top":
            y = int(height * 0.09)
        elif position == "middle":
            y = (height - text_height) // 2
        else:
            y = height - text_height - int(height * 0.10)

        pad_x, pad_y = int(font_size * 0.55), int(font_size * 0.35)
        draw.rounded_rectangle(
            (x - pad_x, y - pad_y, x + text_width + pad_x, y + text_height + pad_y),
            radius=max(10, font_size // 4),
            fill=(0, 0, 0, 150),
        )
        draw.multiline_text(
            (width // 2, y),
            wrapped,
            font=font,
            fill=(255, 255, 255, 255),
            anchor="ma",
            align="center",
            spacing=int(font_size * 0.28),
            stroke_width=2,
            stroke_fill=(12, 12, 12, 255),
        )
        image.save(path)

    def export_clip(
        self,
        source_job_id: str,
        export_job_id: str,
        start: float,
        end: float,
        overlay_text: str,
        position: str,
        progress: Progress,
    ) -> dict:
        source_dir = (self.work_dir / source_job_id).resolve()
        if source_dir.parent != self.work_dir.resolve():
            raise PipelineError("Invalid source job.")
        candidates = [
            p
            for p in source_dir.glob("source.*")
            if p.suffix.lower() in {".mp4", ".mkv", ".webm", ".mov"}
        ]
        if not candidates:
            raise PipelineError("The downloaded source video is missing.")
        source = candidates[0]
        duration = self._probe_duration(source)
        if end > duration + 0.1:
            raise PipelineError("The selected end time is beyond the source video.")

        export_dir = self.work_dir / export_job_id
        export_dir.mkdir(parents=True, exist_ok=False)
        output = export_dir / "moviebarber-clip.mp4"
        progress("Cutting the selected snippet", 18)

        args = [
            "ffmpeg",
            "-y",
            "-ss",
            f"{start:.3f}",
            "-i",
            str(source),
        ]
        if overlay_text.strip():
            width, height = self._probe_dimensions(source)
            caption_path = export_dir / "caption.png"
            self._write_caption_png(
                caption_path, overlay_text.strip(), width, height, position
            )
            args.extend(
                [
                    "-loop",
                    "1",
                    "-i",
                    str(caption_path),
                    "-filter_complex",
                    "[0:v][1:v]overlay=0:0:format=auto[v]",
                    "-map",
                    "[v]",
                    "-map",
                    "0:a?",
                ]
            )
        args.extend(
            [
                "-t",
                f"{end - start:.3f}",
                "-c:v",
                "libx264",
                "-preset",
                "medium",
                "-crf",
                "20",
                "-c:a",
                "aac",
                "-b:a",
                "192k",
                "-movflags",
                "+faststart",
                str(output),
            ]
        )
        progress("Rendering text and optimizing for sharing", 52)
        self._run(args, "FFmpeg export failed")
        progress("Finalizing download", 96)
        return {
            "preview_url": f"/media/{export_job_id}/{output.name}",
            "download_url": f"/download/{export_job_id}/{output.name}",
            "filename": output.name,
        }
