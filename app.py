import os
import math
import re
import sys
import subprocess
import threading
import uuid
import shutil
import time
import json
import zipfile
import sqlite3
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from urllib.parse import urlsplit

from flask import Flask, jsonify, render_template, request, send_from_directory
from werkzeug.exceptions import HTTPException


ROOT = Path(__file__).resolve().parent
UPLOAD_DIR = ROOT / "uploads"
OUTPUT_DIR = ROOT / "web_outputs"
UPLOAD_DIR.mkdir(exist_ok=True)
OUTPUT_DIR.mkdir(exist_ok=True)

app = Flask(__name__)
app.config["ASSET_VERSION"] = "32"
app.config["MAX_CONTENT_LENGTH"] = 2 * 1024 * 1024 * 1024
MAX_ACTIVE_JOBS = 2
JOB_RETENTION_SECONDS = 60 * 60 * 6
jobs = {}
jobs_lock = threading.RLock()
job_executor = ThreadPoolExecutor(max_workers=1, thread_name_prefix="clip-job")
DB_PATH = ROOT / "clipper.db"


def db_connect():
    conn = sqlite3.connect(DB_PATH)
    conn.row_factory = sqlite3.Row
    return conn


def init_db():
    with db_connect() as conn:
        conn.execute("CREATE TABLE IF NOT EXISTS projects (id TEXT PRIMARY KEY, title TEXT NOT NULL, job_id TEXT NOT NULL, created_at REAL NOT NULL, favorite INTEGER NOT NULL DEFAULT 0, custom_hashtags TEXT NOT NULL DEFAULT '', platform TEXT NOT NULL DEFAULT 'tiktok')")


init_db()


@app.errorhandler(413)
def too_large(_error):
    return jsonify(error="Ukuran video terlalu besar. Maksimal 2 GB."), 413


@app.errorhandler(Exception)
def handle_server_error(error):
    if isinstance(error, HTTPException):
        if request.path.startswith("/api/"):
            return jsonify(error=error.description), error.code
        return error
    if request.path.startswith("/api/"):
        app.logger.error("API request failed: %s", error, exc_info=(type(error), error, error.__traceback__))
        return jsonify(error="Terjadi kesalahan pada server. Periksa terminal Clipper."), 500
    raise error


def safe_name(name):
    return re.sub(r"[^A-Za-z0-9_.-]+", "-", name).strip("-") or "video"


def update_job(job_id, **values):
    with jobs_lock:
        if job_id in jobs:
            jobs[job_id].update(values, updated_at=time.time())


def write_job_progress(job_id, percent, label, detail=""):
    progress_path = OUTPUT_DIR / job_id / "progress.txt"
    try:
        progress_path.parent.mkdir(parents=True, exist_ok=True)
        progress_path.write_text(json.dumps({"progress": round(float(percent), 1), "label": label,
                                             "detail": detail}, ensure_ascii=False), encoding="utf-8")
    except OSError:
        pass


def valid_video_url(value):
    try:
        parsed = urlsplit(value)
        host = (parsed.hostname or "").lower().rstrip(".")
        _ = parsed.port  # force invalid-port validation
    except ValueError:
        return False
    allowed = {"youtube.com", "www.youtube.com", "m.youtube.com", "youtu.be", "www.youtu.be"}
    return (parsed.scheme in {"http", "https"} and host in allowed
            and parsed.username is None and parsed.password is None)


def run_job(job_id, source, options):
    progress_file = OUTPUT_DIR / job_id / "progress.txt"
    try:
        update_job(job_id, status="processing", stage="analyzing", progress=5,
                   progress_label="Menyiapkan video", progress_detail="Menyiapkan mesin analisis lokal")
        output_base = OUTPUT_DIR / job_id / "hasil"
        output_base.parent.mkdir(parents=True, exist_ok=True)
        write_job_progress(job_id, 5, "Menyiapkan video", "Menyiapkan mesin analisis lokal")
        manifest_path = OUTPUT_DIR / job_id / "manifest.json"
        cmd = [sys.executable, str(ROOT / "cliper.py"), str(source), "-o", str(output_base),
               "--clips", str(options.get("clips", 4)),
               "--target", str(options.get("target", 25)), "--intensity", options.get("intensity", "balanced"),
               "--resolution", str(options.get("resolution", 1080)),
               "--titles", "--manifest", str(manifest_path), "--focus", ",".join(options.get("focus", []))]
        if options.get("vertical"):
            cmd += ["--face-mode", options.get("face_mode", "auto"),
                    "--face-strategy", options.get("face_strategy", "active"),
                    "--face-index", str(options.get("face_index", 1))]
            if not options.get("face_tracking"):
                cmd.append("--no-face-track")
        if options.get("vertical"):
            cmd.append("--vertical")
        if options.get("smart_highlights"):
            cmd.append("--whisper")
        if options.get("subtitles"):
            cmd += ["--subtitles", "--subtitle-theme", options.get("subtitle_theme", "pop")]
        if not shutil.which("ffmpeg") or not shutil.which("ffprobe"):
            missing = [name for name in ("ffmpeg", "ffprobe") if not shutil.which(name)]
            raise RuntimeError("Program tidak ditemukan: " + ", ".join(missing))
        try:
            process_env = os.environ.copy()
            process_env["CLIPPER_PROGRESS_FILE"] = str(progress_file)
            result = subprocess.run(cmd, cwd=ROOT, capture_output=True, text=True, env=process_env,
                                    encoding="utf-8", errors="replace")
        except FileNotFoundError as exc:
            raise RuntimeError(f"Python executable tidak dapat dijalankan: {sys.executable}") from exc
        if result.returncode != 0:
            raise RuntimeError(result.stderr[-1800:] or result.stdout[-1800:])
        files = sorted((path for path in output_base.parent.glob("hasil_[0-9]*.mp4")
                        if re.fullmatch(r"hasil_\d+\.mp4", path.name)),
                       key=lambda path: int(path.stem.split("_")[-1]))
        if not files:
            raise RuntimeError("Proses selesai tetapi tidak menghasilkan file klip.")
        metadata = {}
        if manifest_path.exists():
            metadata = json.loads(manifest_path.read_text(encoding="utf-8"))
        write_job_progress(job_id, 96, "Mengemas hasil", "Menyatukan klip dan metadata")
        package_path = OUTPUT_DIR / job_id / "clipper-studio.zip"
        with zipfile.ZipFile(package_path, "w", compression=zipfile.ZIP_DEFLATED) as package:
            for file in files:
                package.write(file, file.name)
            package.writestr("metadata.json", json.dumps(metadata, ensure_ascii=False, indent=2))
        update_job(job_id, status="done", stage="done", progress=100, progress_label="Selesai",
                   progress_detail="Semua klip siap ditinjau dan diunduh", outputs=[f.name for f in files],
                   clips=metadata.get("clips", []), source=metadata.get("source", "Video"),
                   package=package_path.name, options=options)
        with db_connect() as conn:
            conn.execute("INSERT OR REPLACE INTO projects(id,title,job_id,created_at,custom_hashtags,platform) VALUES(?,?,?,?,?,?)",
                         (job_id, metadata.get("source", "Proyek baru"), job_id, time.time(),
                          options.get("hashtags", ""), options.get("platform", "tiktok")))
    except Exception as exc:
        app.logger.error("Clip job %s failed: %s", job_id, exc)
        shutil.rmtree(OUTPUT_DIR / job_id, ignore_errors=True)
        message = str(exc)
        dependency_missing = any(token in message for token in (
            "No module named 'faster_whisper'", 'No module named "faster_whisper"',
            "No module named 'numpy'", 'No module named "numpy"',
            "No module named 'yt_dlp'", 'No module named "yt_dlp"',
            "No module named 'mediapipe'", 'No module named "mediapipe"',
            "No module named 'cv2'", 'No module named "cv2"'
        ))
        if dependency_missing:
            python_exe = sys.executable.replace('"', '')
            message = (f'Modul Python tidak ditemukan pada interpreter server: {python_exe}. '
                       'Hentikan server dengan Ctrl+C, lalu dari folder proyek jalankan perintah berikut di PowerShell:\n'
                       f'& "{python_exe}" -m pip install -r requirements.txt\n'
                       f'& "{python_exe}" app.py')
        update_job(job_id, status="error", error=message, stage="error")
    finally:
        if source and Path(source).parent == UPLOAD_DIR:
            try:
                Path(source).unlink(missing_ok=True)
            except OSError:
                pass


def download_and_run(job_id, url, options):
    source = None
    try:
        update_job(job_id, status="downloading", stage="downloading", progress=1,
                   progress_label="Mengunduh video", progress_detail="Menghubungi YouTube")
        template = UPLOAD_DIR / f"{job_id}_youtube.%(ext)s"
        try:
            from yt_dlp import YoutubeDL
        except ImportError as exc:
            raise RuntimeError("Modul yt_dlp tidak tersedia pada interpreter server.") from exc

        def download_progress(data):
            if data.get("status") == "downloading":
                total = data.get("total_bytes") or data.get("total_bytes_estimate")
                downloaded = data.get("downloaded_bytes", 0)
                if total:
                    fraction = min(1.0, downloaded / total)
                    update_job(job_id, progress=round(2 + 22 * fraction, 1),
                               progress_label="Mengunduh video",
                               progress_detail=f"{round(100 * fraction)}% video sumber diunduh")
            elif data.get("status") == "finished":
                update_job(job_id, progress=25, progress_label="Unduhan selesai",
                           progress_detail="Menyiapkan video untuk dianalisis")

        download_options = {"format": "bv*[ext=mp4]+ba[ext=m4a]/b[ext=mp4]/b",
                            "merge_output_format": "mp4", "concurrent_fragment_downloads": 4,
                            "outtmpl": str(template), "noplaylist": True, "no_warnings": True,
                            "quiet": True, "progress_hooks": [download_progress]}
        with YoutubeDL(download_options) as downloader:
            downloader.download([url])
        matches = sorted(UPLOAD_DIR.glob(f"{job_id}_youtube.*"))
        matches = [p for p in matches if p.suffix.lower() in {".mp4", ".mkv", ".webm", ".mov"}]
        if not matches:
            raise RuntimeError("Video YouTube tidak ditemukan setelah diunduh.")
        source = matches[0]
        update_job(job_id, progress=25, progress_label="Unduhan selesai",
                   progress_detail="Video sumber siap dianalisis")
        run_job(job_id, source, options)
    except Exception as exc:
        app.logger.exception("YouTube download job %s failed", job_id)
        update_job(job_id, status="error", stage="error", error=str(exc))
        if source:
            source.unlink(missing_ok=True)
        for leftover in UPLOAD_DIR.glob(f"{job_id}_youtube.*"):
            leftover.unlink(missing_ok=True)


@app.get("/")
def index():
    return render_template("index.html", ai_configured=bool(os.environ.get("OPENAI_API_KEY") or os.environ.get("OPENAI_BASE_URL")))


@app.get("/api/projects")
def projects():
    with db_connect() as conn:
        rows = conn.execute("SELECT * FROM projects ORDER BY created_at DESC").fetchall()
    result = []
    for row in rows:
        item = dict(row)
        with jobs_lock:
            job = jobs.get(item["job_id"], {})
        item["status"] = job.get("status", "expired")
        item["clips"] = len(job.get("outputs", []))
        result.append(item)
    return jsonify(result)


@app.post("/api/face-preview")
def face_preview():
    video = request.files.get("video")
    if not video or not video.filename:
        return jsonify(error="Pilih video terlebih dahulu untuk preview tracking."), 400
    video_path = UPLOAD_DIR / f"preview_{uuid.uuid4().hex}{Path(video.filename).suffix.lower()}"
    try:
        video.save(video_path)
        from cliper import detect_face_trajectory, probe_duration, render_single
        duration = min(20.0, probe_duration(str(video_path)))
        trajectory, info = detect_face_trajectory(str(video_path), 0, duration, 0, 1080,
            request.form.get("face_mode", "auto"), request.form.get("face_strategy", "active"),
            request.form.get("face_strategy") == "keep_all", None,
            int(request.form.get("face_index", 1)))
        preview_path = UPLOAD_DIR / f"preview_{uuid.uuid4().hex}.mp4"
        render_single(str(video_path), 0, duration, str(preview_path), True, False, 0,
                      resolution=1080, threads=2, face_trajectory=trajectory or None)
        preview_id = preview_path.name
        response = jsonify(duration=duration, trajectory=trajectory, info=info, preview_url=f"/api/face-preview/render/{preview_id}")
        return response
    except Exception as exc:
        return jsonify(error=str(exc)), 400
    finally:
        video_path.unlink(missing_ok=True)


@app.get("/api/face-preview/render/<preview_name>")
def face_preview_render(preview_name):
    if not re.fullmatch(r"preview_[0-9a-f]{32}\.mp4", preview_name):
        return jsonify(error="Preview tidak ditemukan."), 404
    path = UPLOAD_DIR / preview_name
    if not path.is_file():
        return jsonify(error="Preview sudah kedaluwarsa."), 404
    response = send_from_directory(UPLOAD_DIR, preview_name, mimetype="video/mp4", conditional=True)
    response.call_on_close(lambda: path.unlink(missing_ok=True))
    return response


@app.patch("/api/projects/<project_id>")
def update_project(project_id):
    payload = request.get_json(silent=True) or {}
    with db_connect() as conn:
        row = conn.execute("SELECT id FROM projects WHERE id=?", (project_id,)).fetchone()
        if not row:
            return jsonify(error="Proyek tidak ditemukan."), 404
        if "favorite" in payload:
            conn.execute("UPDATE projects SET favorite=? WHERE id=?", (int(bool(payload["favorite"])), project_id))
        if "title" in payload:
            title = str(payload["title"]).strip()[:120]
            if title:
                conn.execute("UPDATE projects SET title=? WHERE id=?", (title, project_id))
    return jsonify(ok=True)


@app.delete("/api/projects/<project_id>")
def delete_project(project_id):
    if not re.fullmatch(r"[0-9a-f]{32}", project_id):
        return jsonify(error="Proyek tidak ditemukan."), 404
    with jobs_lock:
        job = jobs.get(project_id)
        if job and job.get("status") in {"queued", "downloading", "processing"}:
            return jsonify(error="Proyek sedang diproses dan belum dapat dihapus."), 409
    with db_connect() as conn:
        cursor = conn.execute("DELETE FROM projects WHERE id=?", (project_id,))
        if cursor.rowcount == 0:
            return jsonify(error="Proyek tidak ditemukan."), 404
    with jobs_lock:
        jobs.pop(project_id, None)
    shutil.rmtree(OUTPUT_DIR / project_id, ignore_errors=True)
    return jsonify(ok=True)


@app.get("/favicon.ico")
def favicon():
    return ("", 204)


@app.post("/api/clip")
def create_clip():
    source_type = request.form.get("source_type", "file")
    if source_type not in {"file", "url"}:
        return jsonify(error="Pilih sumber video yang valid."), 400
    if source_type == "url":
        url = request.form.get("url", "").strip()
        if not valid_video_url(url):
            return jsonify(error="Masukkan URL YouTube yang valid."), 400
    uploaded = request.files.get("video") if source_type == "file" else None
    if source_type == "file" and (not uploaded or not uploaded.filename):
        return jsonify(error="Pilih file video terlebih dahulu."), 400
    if uploaded and Path(uploaded.filename).suffix.lower() not in {".mp4", ".mov", ".mkv", ".webm", ".avi", ".m4v"}:
        return jsonify(error="Format video belum didukung. Gunakan MP4, MOV, MKV, WebM, AVI, atau M4V."), 400
    try:
        clips = int(request.form.get("clips", 4))
        target = float(request.form.get("target", 25))
        intensity = request.form.get("intensity", "balanced")
        resolution = int(request.form.get("resolution", 1080))
        if clips < 1 or clips > 15 or not math.isfinite(target) or not 5 <= target <= 90:
            raise ValueError
        if intensity not in {"balanced", "viral", "story"}:
            raise ValueError
        if resolution not in {720, 1080}:
            raise ValueError
    except (TypeError, ValueError):
        return jsonify(error="Jumlah klip harus 1–15 dan durasi harus 5–90 detik."), 400
    options = {"clips": clips, "target": target,
               "intensity": intensity,
               "resolution": resolution,
               "vertical": request.form.get("format", "landscape") == "vertical",
               "smart_highlights": request.form.get("smart_highlights") == "on" or request.form.get("subtitles") == "on",
               "subtitles": request.form.get("subtitles") == "on",
               "subtitle_theme": request.form.get("subtitle_theme", "pop")
               if request.form.get("subtitle_theme", "pop") in {"pop", "clean", "neon"} else "pop",
               "focus": [x for x in request.form.getlist("focus") if x in {"viral_hook", "educational", "inspirational", "positive_message", "interesting_insight", "storytelling", "problem_solution", "debate", "entertainment"}],
               "hashtags": " ".join(dict.fromkeys(re.findall(r"#[\w]+", request.form.get("hashtags", ""))))[:1000],
               "platform": request.form.get("platform", "tiktok") if request.form.get("platform") in {"instagram", "tiktok", "youtube", "facebook"} else "tiktok"}
    options.update({
        "face_tracking": request.form.get("face_tracking") == "on",
        "face_mode": request.form.get("face_mode", "auto") if request.form.get("face_mode") in {"auto", "single", "multi"} else "auto",
        "face_strategy": request.form.get("face_strategy", "active") if request.form.get("face_strategy") in {"active", "keep_all", "switch"} else "active",
        "face_index": max(1, min(8, int(request.form.get("face_index", 1) or 1))),
    })
    if options["vertical"] and options["face_tracking"]:
        try:
            from cliper import validate_face_tracking
            validate_face_tracking()
        except Exception as exc:
            return jsonify(error=str(exc)), 503
    job_id = uuid.uuid4().hex
    source = None
    try:
        with jobs_lock:
            now = time.time()
            for old_id, old_job in list(jobs.items()):
                if old_job.get("status") == "error" and now - old_job.get("updated_at", now) > JOB_RETENTION_SECONDS:
                    jobs.pop(old_id, None)
            active_count = sum(job["status"] in {"queued", "downloading", "processing"} for job in jobs.values())
            if active_count >= MAX_ACTIVE_JOBS:
                return jsonify(error="Antrean clipping sedang penuh. Tunggu satu proses selesai lalu coba lagi."), 429
            jobs[job_id] = {"status": "queued", "stage": "queued", "outputs": [], "error": None,
                            "updated_at": now, "options": options}
        if uploaded:
            source = UPLOAD_DIR / f"{job_id}_{safe_name(uploaded.filename)}"
            uploaded.save(source)
        task = run_job if source_type == "file" else download_and_run
        args = (job_id, source, options) if source_type == "file" else (job_id, url, options)
        job_executor.submit(task, *args)
    except Exception:
        if source:
            source.unlink(missing_ok=True)
        with jobs_lock:
            jobs.pop(job_id, None)
        app.logger.exception("Could not queue clip job")
        return jsonify(error="Clipper tidak dapat memulai proses. Coba lagi."), 500
    return jsonify(job_id=job_id)


@app.get("/api/jobs/<job_id>")
def job_status(job_id):
    if not re.fullmatch(r"[0-9a-f]{32}", job_id):
        return jsonify(error="Job tidak ditemukan."), 404
    with jobs_lock:
        job = jobs.get(job_id)
        result = dict(job) if job else None
    if not result:
        return jsonify(error="Job tidak ditemukan."), 404
    result.pop("updated_at", None)
    if result.get("status") in {"processing", "downloading"}:
        progress_file = OUTPUT_DIR / job_id / "progress.txt"
        try:
            progress_data = json.loads(progress_file.read_text(encoding="utf-8"))
            result["progress"] = progress_data.get("progress", result.get("progress", 0))
            result["progress_label"] = progress_data.get("label", result.get("progress_label"))
            result["progress_detail"] = progress_data.get("detail", result.get("progress_detail"))
            if result.get("progress_label") == "Rendering":
                result["stage"] = "rendering"
        except OSError:
            pass
        except (json.JSONDecodeError, TypeError):
            pass
    result["urls"] = [f"/outputs/{job_id}/{name}" for name in result.get("outputs", [])]
    result["options"] = result.get("options", {})
    if result.get("package"):
        result["package_url"] = f"/outputs/{job_id}/{result['package']}"
    return jsonify(result)


@app.get("/outputs/<job_id>/<path:filename>")
def output_file(job_id, filename):
    if not re.fullmatch(r"[0-9a-f]{32}", job_id):
        return jsonify(error="File tidak ditemukan."), 404
    with jobs_lock:
        job = jobs.get(job_id)
        allowed = set(job.get("outputs", [])) if job and job.get("status") == "done" else set()
        if job and job.get("status") == "done" and job.get("package"):
            allowed.add(job["package"])
        if job and job.get("status") == "done":
            allowed.add("manifest.json")
    if filename not in allowed:
        return jsonify(error="File tidak ditemukan."), 404
    return send_from_directory(OUTPUT_DIR / job_id, filename, as_attachment=False)


if __name__ == "__main__":
    host = os.environ.get("CLIPPER_HOST", "127.0.0.1")
    port = int(os.environ.get("PORT", "5000"))
    app.run(debug=False, host=host, port=port, threaded=True)
