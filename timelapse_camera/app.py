from __future__ import annotations

import json
import os
import secrets
import shutil
import subprocess
import tempfile
import threading
import time
import zipfile
from datetime import datetime
from pathlib import Path
from typing import Any
from urllib.parse import urlsplit

from flask import Flask, abort, flash, jsonify, redirect, render_template, request, send_file, send_from_directory, url_for
from werkzeug.utils import secure_filename

BASE_DIR = Path(__file__).resolve().parent
PHOTO_DIR = Path(os.environ.get("PHOTO_DIR", BASE_DIR / "static" / "photos")).expanduser()
CONFIG_FILE = Path(os.environ.get("PHOTO_CONFIG", BASE_DIR / "config.json")).expanduser()
USB_MOUNT = Path(os.environ.get("PHOTO_USB_MOUNT", "/media/usb")).expanduser()
ALLOWED_EXTENSIONS = {".jpg", ".jpeg", ".png"}
VIDEO_EXTENSIONS = {".mp4"}
CAMERA_TIMEOUT = int(os.environ.get("CAMERA_TIMEOUT", "45"))
FFMPEG_TIMEOUT = int(os.environ.get("FFMPEG_TIMEOUT", "3600"))
RESOLUTIONS = ("1920x1080", "1280x720", "640x480")

app = Flask(__name__)
app.secret_key = os.environ.get("PHOTO_SECRET_KEY") or secrets.token_hex(32)
app.config["MAX_CONTENT_LENGTH"] = 16 * 1024 * 1024
PHOTO_DIR.mkdir(parents=True, exist_ok=True)

DEFAULT_CONFIG = {
    "count": 3, "interval": 5, "storage": "internal", "mode": "manual",
    "tl_fps": 24, "tl_resolution": "1280x720",
}
config_lock = threading.RLock()
state_lock = threading.RLock()
camera_lock = threading.Lock()
config: dict[str, Any] = DEFAULT_CONFIG.copy()
state = {
    "active": False, "cancel_requested": False, "current": 0, "total": 0,
    "remaining": 0, "last_photo": None, "message": "Bereit", "started_at": None,
}
stop_event = threading.Event()


def load_config() -> None:
    global config
    try:
        data = json.loads(CONFIG_FILE.read_text(encoding="utf-8"))
        merged = DEFAULT_CONFIG | data
        merged["count"] = max(1, min(100000, int(merged["count"])))
        merged["interval"] = max(1, min(86400, int(merged["interval"])))
        merged["tl_fps"] = max(1, min(120, int(merged["tl_fps"])))
        if merged["tl_resolution"] not in RESOLUTIONS:
            merged["tl_resolution"] = "1280x720"
        if merged["storage"] not in ("internal", "external"):
            merged["storage"] = "internal"
        if merged["mode"] not in ("manual", "auto"):
            merged["mode"] = "manual"
        config = merged
    except (OSError, ValueError, TypeError, json.JSONDecodeError):
        config = DEFAULT_CONFIG.copy()
        save_config()


def save_config() -> None:
    CONFIG_FILE.parent.mkdir(parents=True, exist_ok=True)
    with config_lock:
        fd, tmp_name = tempfile.mkstemp(prefix="config-", suffix=".json", dir=CONFIG_FILE.parent)
        try:
            with os.fdopen(fd, "w", encoding="utf-8") as handle:
                json.dump(config, handle, indent=2, ensure_ascii=False)
                handle.flush()
                os.fsync(handle.fileno())
            os.replace(tmp_name, CONFIG_FILE)
        finally:
            if os.path.exists(tmp_name):
                os.unlink(tmp_name)


def get_save_dir() -> Path:
    with config_lock:
        use_external = config["storage"] == "external"
    if use_external and USB_MOUNT.is_mount():
        folder = USB_MOUNT / "photos"
    else:
        folder = PHOTO_DIR
    folder.mkdir(parents=True, exist_ok=True)
    return folder


def video_dir() -> Path:
    folder = get_save_dir() / "videos"
    folder.mkdir(parents=True, exist_ok=True)
    return folder


def disk_info(path: Path) -> dict[str, Any]:
    try:
        usage = shutil.disk_usage(path)
        return {"free_bytes": usage.free, "free_human": format_bytes(usage.free), "total_bytes": usage.total}
    except OSError:
        return {"free_bytes": 0, "free_human": "nicht verfügbar", "total_bytes": 0}


def format_bytes(size: int) -> str:
    value = float(size)
    for unit in ("B", "KB", "MB", "GB", "TB"):
        if value < 1024 or unit == "TB":
            return f"{value:.1f} {unit}"
        value /= 1024
    return f"{value:.1f} TB"


def camera_command(args: list[str], timeout: int = CAMERA_TIMEOUT) -> subprocess.CompletedProcess:
    return subprocess.run(["gphoto2", *args], capture_output=True, text=True, timeout=timeout, check=False)


def camera_status() -> dict[str, Any]:
    try:
        result = camera_command(["--auto-detect"], timeout=12)
        output = (result.stdout or "") + (result.stderr or "")
        detected = result.returncode == 0 and any(line.strip().startswith(("Canon", "EOS")) for line in output.splitlines())
        return {"connected": detected, "details": output.strip()[-1200:], "error": None}
    except FileNotFoundError:
        return {"connected": False, "details": "", "error": "gphoto2 ist nicht installiert."}
    except subprocess.TimeoutExpired:
        return {"connected": False, "details": "", "error": "Kamera-Erkennung hat das Zeitlimit überschritten."}


def take_photo() -> str:
    timestamp = datetime.now().strftime("%Y%m%d_%H%M%S_%f")
    filename = f"photo_{timestamp}.jpg"
    destination = get_save_dir() / filename
    with camera_lock:
        try:
            result = camera_command(["--capture-image-and-download", "--filename", str(destination)])
        except FileNotFoundError as exc:
            raise RuntimeError("gphoto2 wurde nicht gefunden. Bitte installieren.") from exc
        except subprocess.TimeoutExpired as exc:
            raise RuntimeError("Zeitüberschreitung bei der Kameraaufnahme.") from exc
    if result.returncode != 0:
        detail = (result.stderr or result.stdout or "Unbekannter gphoto2-Fehler").strip()
        raise RuntimeError(detail[-1500:])
    if not destination.exists():
        raise RuntimeError("gphoto2 meldete Erfolg, aber die Bilddatei wurde nicht gefunden.")
    with state_lock:
        state["last_photo"] = filename
        state["message"] = f"Foto gespeichert: {filename}"
    return filename


def automation_worker(count: int, interval: int) -> None:
    with state_lock:
        state.update(active=True, cancel_requested=False, current=0, total=count,
                     remaining=count, message="Automatik läuft", started_at=datetime.now().isoformat(timespec="seconds"))
    stop_event.clear()
    try:
        for index in range(count):
            if stop_event.is_set():
                break
            try:
                take_photo()
            except Exception as exc:
                with state_lock:
                    state["message"] = f"Kamera-Fehler: {exc}"
                break
            with state_lock:
                state["current"] = index + 1
                state["remaining"] = count - index - 1
            if index < count - 1 and stop_event.wait(interval):
                break
        with state_lock:
            if stop_event.is_set():
                state["message"] = "Automatik abgebrochen"
            elif state["current"] == count:
                state["message"] = "Automatik abgeschlossen"
    finally:
        with state_lock:
            state["active"] = False
            state["cancel_requested"] = False
            state["remaining"] = 0
        stop_event.clear()


def safe_photo_name(name: str) -> str:
    clean = secure_filename(name)
    if clean != name or Path(clean).suffix.lower() not in ALLOWED_EXTENSIONS:
        abort(400, "Ungültiger Dateiname.")
    return clean


def safe_video_name(name: str) -> str:
    clean = secure_filename(name)
    if clean != name or Path(clean).suffix.lower() not in VIDEO_EXTENSIONS:
        abort(400, "Ungültiger Videodateiname.")
    return clean


def prepare_frames(source_dir: Path, temp_dir: Path) -> int:
    images = sorted(
        (p for p in source_dir.iterdir() if p.is_file() and p.suffix.lower() in ALLOWED_EXTENSIONS),
        key=lambda p: p.name,
    )
    if not images:
        raise ValueError("Keine JPG-, JPEG- oder PNG-Bilder im Fotoordner gefunden.")
    for i, source in enumerate(images, 1):
        shutil.copy2(source, temp_dir / f"frame{i:06d}.jpg")
    return len(images)


def create_timelapse(source_dir: Path, fps: int, resolution: str, output_file: str) -> tuple[Path, int]:
    if shutil.which("ffmpeg") is None:
        raise RuntimeError("ffmpeg ist nicht installiert. Bitte mit 'sudo apt install ffmpeg' nachinstallieren.")
    if not source_dir.is_dir():
        raise ValueError("Der Fotoordner existiert nicht.")
    output = video_dir() / output_file
    if output.exists():
        raise ValueError(f"Die Datei '{output_file}' existiert bereits. Bitte einen anderen Namen wählen.")
    temp_dir = Path(tempfile.mkdtemp(prefix="timelapse-frames-"))
    try:
        number = prepare_frames(source_dir, temp_dir)
        cmd = ["ffmpeg", "-y", "-framerate", str(fps), "-i", str(temp_dir / "frame%06d.jpg"),
               "-s", resolution, "-c:v", "libx264", "-pix_fmt", "yuv420p", str(output)]
        result = subprocess.run(cmd, capture_output=True, text=True, timeout=FFMPEG_TIMEOUT, check=False)
        if result.returncode != 0:
            detail = (result.stderr or result.stdout or "Unbekannter ffmpeg-Fehler").strip()
            raise RuntimeError(detail[-1800:])
        if not output.exists():
            raise RuntimeError("ffmpeg meldete Erfolg, aber die Videodatei wurde nicht gefunden.")
        return output, number
    finally:
        shutil.rmtree(temp_dir, ignore_errors=True)


load_config()


@app.before_request
def reject_foreign_origins():
    if request.method not in ("POST", "PUT", "PATCH", "DELETE"):
        return None
    source = request.headers.get("Origin") or request.headers.get("Referer")
    if not source:
        return None
    parsed = urlsplit(source)
    if parsed.scheme not in ("http", "https") or parsed.netloc != request.host:
        return "Anfrage abgelehnt: Anfrage stammt von einer fremden Seite (CSRF-Schutz).", 403
    return None


@app.get("/")
def index():
    with config_lock:
        cfg = config.copy()
    with state_lock:
        snapshot = state.copy()
    internal_info = disk_info(PHOTO_DIR)
    external_info = disk_info(USB_MOUNT) if USB_MOUNT.is_mount() else {"free_human": "nicht angeschlossen", "free_bytes": 0}
    last_photo = snapshot["last_photo"]
    if not last_photo:
        candidates = sorted((p for p in get_save_dir().iterdir() if p.suffix.lower() in ALLOWED_EXTENSIONS), reverse=True)
        last_photo = candidates[0].name if candidates else None
    return render_template("index.html", cfg=cfg, state=snapshot, last_photo=last_photo,
                           internal_info=internal_info, external_info=external_info)


@app.post("/settings")
def settings():
    try:
        count = max(1, min(100000, int(request.form.get("count", config["count"]))))
        interval = max(1, min(86400, int(request.form.get("interval", config["interval"]))))
    except ValueError:
        flash("Bitte gültige Zahlen für Anzahl und Intervall eingeben.", "danger")
        return redirect(url_for("index"))
    with config_lock:
        config["count"] = count
        config["interval"] = interval
        config["mode"] = request.form.get("mode", config["mode"])
        if config["mode"] not in ("manual", "auto"):
            config["mode"] = "manual"
        save_config()
    return redirect(url_for("index"))


@app.post("/mode")
def set_mode():
    mode = request.form.get("mode")
    if mode in ("manual", "auto"):
        with config_lock:
            config["mode"] = mode
            save_config()
    return redirect(url_for("index"))


@app.post("/storage")
def set_storage():
    storage = request.form.get("storage")
    if storage in ("internal", "external"):
        if storage == "external" and not USB_MOUNT.is_mount():
            flash(f"USB-Speicher unter {USB_MOUNT} ist nicht eingehängt. Es wird intern gespeichert.", "warning")
        with config_lock:
            config["storage"] = storage
            save_config()
    return redirect(url_for("index"))


@app.post("/capture")
def capture():
    with state_lock:
        if state["active"]:
            flash("Während der Automatik ist keine manuelle Aufnahme möglich.", "warning")
            return redirect(url_for("index"))
    try:
        take_photo()
        flash("Foto erfolgreich aufgenommen.", "success")
    except Exception as exc:
        flash(f"Aufnahme fehlgeschlagen: {exc}", "danger")
    return redirect(url_for("index"))


@app.post("/start")
def start_automation():
    with state_lock:
        if state["active"]:
            flash("Die Automatik läuft bereits.", "warning")
            return redirect(url_for("index"))
    with config_lock:
        try:
            config["count"] = max(1, min(100000, int(request.form.get("count", config["count"]))))
            config["interval"] = max(1, min(86400, int(request.form.get("interval", config["interval"]))))
        except ValueError:
            flash("Bitte gültige Zahlen für Anzahl und Intervall eingeben.", "danger")
            return redirect(url_for("index"))
        config["mode"] = "auto"
        save_config()
        count, interval = config["count"], config["interval"]
    worker = threading.Thread(target=automation_worker, args=(count, interval), daemon=True, name="photo-automation")
    worker.start()
    return redirect(url_for("index"))


@app.post("/stop")
def stop_automation():
    with state_lock:
        if state["active"]:
            state["cancel_requested"] = True
            state["message"] = "Abbruch wird ausgeführt …"
            stop_event.set()
    return redirect(url_for("index"))


@app.get("/status")
def status():
    with state_lock:
        result = state.copy()
    result["percent"] = int(result["current"] / result["total"] * 100) if result["total"] else 0
    return jsonify(result)


@app.get("/camera-status")
def camera_status_route():
    return jsonify(camera_status())


@app.get("/gallery")
def gallery():
    folder = get_save_dir()
    photos = []
    for path in sorted(folder.iterdir(), key=lambda p: p.name, reverse=True):
        if path.is_file() and path.suffix.lower() in ALLOWED_EXTENSIONS:
            photos.append({"name": path.name, "date": datetime.fromtimestamp(path.stat().st_mtime).strftime("%d.%m.%Y %H:%M:%S"),
                           "size": format_bytes(path.stat().st_size)})
    return render_template("gallery.html", photos=photos, storage=config["storage"])


@app.post("/gallery/action")
def gallery_action():
    folder = get_save_dir()
    selected = request.form.getlist("selected")
    action = request.form.get("action")
    safe_names = [safe_photo_name(name) for name in selected]
    existing = [name for name in safe_names if (folder / name).is_file()]
    if action == "delete":
        for name in existing:
            (folder / name).unlink(missing_ok=True)
        flash(f"{len(existing)} Bild(er) gelöscht.", "success")
        return redirect(url_for("gallery"))
    if action == "download":
        if not existing:
            flash("Keine Bilder ausgewählt.", "warning")
            return redirect(url_for("gallery"))
        if len(existing) == 1:
            return send_from_directory(folder, existing[0], as_attachment=True)
        temp = tempfile.NamedTemporaryFile(prefix="photos-", suffix=".zip", delete=False)
        temp.close()
        with zipfile.ZipFile(temp.name, "w", zipfile.ZIP_DEFLATED) as archive:
            for name in existing:
                archive.write(folder / name, arcname=name)
        return send_file(temp.name, as_attachment=True, download_name="fotos.zip")
    abort(400, "Unbekannte Aktion.")


@app.get("/photos/<path:filename>")
def photo_file(filename):
    name = safe_photo_name(filename)
    return send_from_directory(get_save_dir(), name)


@app.get("/timelapse")
def timelapse_page():
    with config_lock:
        cfg = config.copy()
    folder = get_save_dir()
    photo_count = sum(1 for p in folder.iterdir() if p.is_file() and p.suffix.lower() in ALLOWED_EXTENSIONS)
    videos = []
    for path in sorted(video_dir().iterdir(), key=lambda p: p.name, reverse=True):
        if path.is_file() and path.suffix.lower() in VIDEO_EXTENSIONS:
            videos.append({"name": path.name, "date": datetime.fromtimestamp(path.stat().st_mtime).strftime("%d.%m.%Y %H:%M:%S"),
                           "size": format_bytes(path.stat().st_size)})
    return render_template("timelapse.html", cfg=cfg, photo_count=photo_count, videos=videos,
                           storage=cfg["storage"], ffmpeg_available=shutil.which("ffmpeg") is not None)


@app.post("/timelapse/create")
def timelapse_create():
    with state_lock:
        if state["active"]:
            flash("Während der laufenden Foto-Automatik kann kein Zeitraffer erstellt werden.", "warning")
            return redirect(url_for("timelapse_page"))
    try:
        fps = max(1, min(120, int(request.form.get("fps", config["tl_fps"]))))
    except ValueError:
        flash("Bitte eine gültige Zahl für Bilder pro Sekunde eingeben.", "danger")
        return redirect(url_for("timelapse_page"))
    resolution = request.form.get("resolution", config["tl_resolution"])
    if resolution not in RESOLUTIONS:
        flash("Ungültige Auflösung.", "danger")
        return redirect(url_for("timelapse_page"))
    output_file = request.form.get("output_file", "timelapse.mp4").strip()
    if not output_file or Path(output_file).name != output_file or not output_file.lower().endswith(".mp4"):
        flash("Bitte einen gültigen MP4-Dateinamen ohne Ordnerpfad eingeben.", "danger")
        return redirect(url_for("timelapse_page"))
    with config_lock:
        config["tl_fps"] = fps
        config["tl_resolution"] = resolution
        save_config()
    source_dir = get_save_dir()
    try:
        output, number = create_timelapse(source_dir, fps, resolution, output_file)
        flash(f"Zeitraffer erstellt: {output.name} aus {number} Bildern ({format_bytes(output.stat().st_size)}).", "success")
    except subprocess.TimeoutExpired:
        flash("Die Videoerstellung hat das Zeitlimit überschritten.", "danger")
    except (RuntimeError, ValueError) as exc:
        flash(f"Zeitraffer fehlgeschlagen: {exc}", "danger")
    except OSError as exc:
        flash(f"Zeitraffer fehlgeschlagen: {exc}", "danger")
    return redirect(url_for("timelapse_page"))


@app.get("/timelapse/download/<path:filename>")
def timelapse_download(filename):
    name = safe_video_name(filename)
    return send_from_directory(video_dir(), name, as_attachment=True)


@app.post("/timelapse/delete")
def timelapse_delete():
    name = safe_video_name(request.form.get("name", ""))
    path = video_dir() / name
    if path.is_file():
        path.unlink()
        flash(f"Video '{name}' gelöscht.", "success")
    else:
        flash("Video nicht gefunden.", "warning")
    return redirect(url_for("timelapse_page"))


if __name__ == "__main__":
    app.run(host="0.0.0.0", port=int(os.environ.get("PHOTO_PORT", "5000")), debug=False, threaded=True)
