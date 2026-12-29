# Timelapse Camera

Kombinierte Kamerasteuerung und Zeitraffer-App für Raspberry Pi (Flask + `gphoto2` + `ffmpeg`). Die frühere Trennung in Foto-App (Port 5000) und Timelapse-GUI (Port 8080) entfällt: Alles läuft in **einer** App auf **einem** Port.

## Funktionen

- Manuelle Einzelaufnahme und Automatik mit Anzahl/Intervall, Live-Countdown und Abbrechen
- Persistente Einstellungen in `config.json` (inkl. Zeitraffer-Einstellungen)
- Interne Speicherung oder USB-Speicher unter `/media/usb/photos`
- Galerie mit Datum/Uhrzeit, Mehrfachauswahl, ZIP-Download und Löschen
- **Zeitraffer-Erstellung direkt aus der App**: Quelle ist immer der aktuelle Foto-Speicherort, Ausgabe als MP4 (H.264) im Unterordner `videos`, mit Download und Löschen
- Kamerastatus über `gphoto2 --auto-detect`
- Grundlegender CSRF-Schutz über Origin-/Referer-Prüfung
- Kein App-Wechsel, kein `switch_app.sh`, kein zweiter Service mehr nötig

## Voraussetzungen

- Raspberry Pi OS / Debian Bookworm, 32-bit
- Canon-Kamera per USB, von `gphoto2` unterstützt
- Python 3 und `venv`
- `gphoto2`
- `ffmpeg`

```bash
sudo apt update
sudo apt install -y python3 python3-venv python3-pip gphoto2 ffmpeg
```

## Installation

```bash
mkdir -p /home/dreas/timelapse_camera
# Inhalt des Ordners timelapse_camera/ nach /home/dreas/timelapse_camera kopieren
cd /home/dreas/timelapse_camera
python3 -m venv venv
./venv/bin/pip install --upgrade pip
./venv/bin/pip install -r requirements.txt
```

Kamera testen:

```bash
gphoto2 --auto-detect
```

Falls ein Desktopdienst die Kamera exklusiv beansprucht, muss die automatische GVFS-PTP-Einbindung deaktiviert werden.

## Manueller Start

```bash
cd /home/dreas/timelapse_camera
./venv/bin/python app.py
```

Aufruf: `http://<RASPBERRY-PI-IP>:5000`

## systemd Autostart (User-Service)

```bash
mkdir -p ~/.config/systemd/user
cp systemd/timelapse_camera.service ~/.config/systemd/user/
systemctl --user daemon-reload
systemctl --user enable --now timelapse_camera.service
sudo loginctl enable-linger dreas
```

Status und Logs:

```bash
systemctl --user status timelapse_camera.service
journalctl --user -u timelapse_camera.service -n 100 --no-pager
```

Falls die alte `photo_app.service` oder `timelapse_gui.service` noch aktiv ist, zuerst deaktivieren:

```bash
systemctl --user disable --now photo_app.service timelapse_gui.service
```

## Migration von CCC-Canon-Camera-Control

- `config.json` der alten Foto-App kann in den neuen Ordner kopiert werden; zusätzliche Zeitraffer-Einstellungen (`tl_fps`, `tl_resolution`) werden beim ersten Start ergänzt.
- Vorhandene Fotos einfach in den neuen Fotoordner (`static/photos/`) kopieren; alternativ `PHOTO_DIR` per Umgebungsvariable auf den alten Ordner setzen.
- `scripts/switch_app.sh` und beide alten Services können entfernt werden.

## Zeitraffer-Erstellung

- Quelle: aktueller Foto-Speicherort (intern oder USB), alle JPG/JPEG/PNG-Dateien in alphabetischer Reihenfolge (Kamerafotos sind über den Zeitstempel im Dateinamen korrekt sortiert).
- Ausgabe: MP4 (H.264, `yuv420p`) im Unterordner `videos` des Speicherorts.
- Die Erstellung läuft synchron; bei großen Projekten kann das einige Minuten dauern. Zeitlimit standardmäßig 3600 Sekunden.

## Konfiguration / Umgebungsvariablen

- `PHOTO_DIR` – interner Fotoordner (Standard: `static/photos/` im Projekt)
- `PHOTO_CONFIG` – Pfad der `config.json`
- `PHOTO_USB_MOUNT` – USB-Mountpunkt (Standard: `/media/usb`)
- `PHOTO_PORT` – Port (Standard: `5000`)
- `CAMERA_TIMEOUT` – Timeout für gphoto2 (Standard: `45`)
- `FFMPEG_TIMEOUT` – Timeout für die Videoerstellung (Standard: `3600`)
- `PHOTO_SECRET_KEY` – fester Flask-Secret-Key (sonst zufällig pro Start)

## Sicherheitshinweise

Diese App ist für ein vertrauenswürdiges lokales Netzwerk gedacht. Sie enthält keine Benutzeranmeldung und sollte nicht direkt ins Internet freigegeben werden. Ein grundlegender CSRF-Schutz über Origin-/Referer-Prüfung ist enthalten; für Fernzugriff VPN oder ein Reverse Proxy mit Authentifizierung und HTTPS verwenden.

## Hinweis

Unabhängiges Community-Projekt, keine Verbindung zu Canon. Kamerakompatibilität hängt von Modell, Firmware und gphoto2-Version ab.
