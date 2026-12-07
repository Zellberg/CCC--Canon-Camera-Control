from pathlib import Path
import os, shutil, subprocess
from urllib.parse import urlsplit
from flask import Flask, render_template, request, redirect, url_for, send_from_directory, flash

BASE = Path(__file__).resolve().parent
TEMP = BASE / "temp"
LAST_FOLDER = BASE / "last_folder.txt"
app = Flask(__name__)


def load_last_folder():
    try:
        return LAST_FOLDER.read_text(encoding="utf-8").strip()
    except OSError:
        return ""


def prepare_frames(folder: Path) -> int:
    if not folder.is_dir():
        raise ValueError("Der Bildordner existiert nicht.")
    images = sorted((p for p in folder.iterdir() if p.is_file() and p.suffix.lower() in {".jpg", ".jpeg", ".png"}), key=lambda p: p.name)
    if not images:
        raise ValueError("Keine JPG-, JPEG- oder PNG-Bilder im Ordner gefunden.")
    if TEMP.exists():
        shutil.rmtree(TEMP)
    TEMP.mkdir(parents=True)
    for i, source in enumerate(images, 1):
        shutil.copy2(source, TEMP / f"frame{i:06d}.jpg")
    return len(images)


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


@app.route("/", methods=["GET", "POST"])
def index():
    status, last_video = "", ""
    last_folder = load_last_folder()
    if request.method == "POST":
        try:
            folder = Path(request.form.get("image_folder", "").strip()).expanduser().resolve()
            fps = int(request.form.get("fps", "24"))
            resolution = request.form.get("resolution", "1280x720")
            output_file = request.form.get("output_file", "timelapse.mp4").strip()
            if fps < 1 or fps > 120:
                raise ValueError("FPS muss zwischen 1 und 120 liegen.")
            if not output_file or Path(output_file).name != output_file or not output_file.lower().endswith(".mp4"):
                raise ValueError("Bitte einen gültigen MP4-Dateinamen ohne Ordnerpfad eingeben.")
            if resolution not in {"1920x1080", "1280x720", "640x480"}:
                raise ValueError("Ungültige Auflösung.")
            number = prepare_frames(folder)
            LAST_FOLDER.write_text(str(folder), encoding="utf-8")
            output = folder / output_file
            cmd = ["ffmpeg", "-y", "-framerate", str(fps), "-i", str(TEMP / "frame%06d.jpg"),
                   "-s", resolution, "-c:v", "libx264", "-pix_fmt", "yuv420p", str(output)]
            result = subprocess.run(cmd, capture_output=True, text=True, timeout=3600)
            if result.returncode:
                raise RuntimeError((result.stderr or "ffmpeg-Fehler")[-1800:])
            status, last_video, last_folder = f"Video erstellt aus {number} Bildern.", output_file, str(folder)
        except Exception as exc:
            status = f"Fehler: {exc}"
    return render_template("index.html", status=status, last_folder=last_folder, last_video=last_video)


@app.get("/download/<path:filename>")
def download_file(filename):
    folder = load_last_folder()
    if not folder or Path(filename).name != filename:
        return "Ungültiger Download", 400
    return send_from_directory(folder, filename, as_attachment=True)


@app.post("/switch")
def switch_app():
    host = request.host.split(":")[0]
    destination = f"http://{host}:5000/"
    try:
        subprocess.Popen(["/usr/bin/systemd-run", "--user", "--collect", "--unit=timelapse-app-switch",
                          "/usr/local/bin/switch_app.sh", "photo"], start_new_session=True,
                         stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    except OSError:
        return f"<html><body>Wechsel fehlgeschlagen: systemd-run ist nicht verfügbar. <a href='{destination}'>Foto-App öffnen</a></body></html>", 500
    return f"<html><meta http-equiv='refresh' content='3;url={destination}'><body>Wechsel zur Foto-App … <a href='{destination}'>Öffnen</a></body></html>"


if __name__ == "__main__":
    app.run(host="0.0.0.0", port=8080, debug=False)
