# CCC – Canon Camera Control

Webbasierte Canon-Kamerasteuerung für Raspberry Pi (getestete Zielplattform: Raspberry Pi OS / Debian Bookworm 32-bit) mit Flask und `gphoto2`.

## Funktionen

- Manuelle Einzelaufnahme und Automatik mit Anzahl/Intervall
- Persistente Einstellungen in `config.json`
- Live-Countdown, Fortschrittsanzeige und Abbrechen der Automatik
- Interne Speicherung oder USB-Speicher unter `/media/usb/photos`
- Galerie mit Datum/Uhrzeit, Mehrfachauswahl, Alle markieren, ZIP-Download und Löschen
- Kamerastatus über `gphoto2 --auto-detect`
- Optionaler Wechsel zwischen Foto-App (Port 5000) und Timelapse-GUI (Port 8080)

## Voraussetzungen

- Raspberry Pi OS / Debian Bookworm, 32-bit
- Canon-Kamera per USB, von `gphoto2` unterstützt
- Python 3 und `venv`
- `gphoto2`
- `ffmpeg` (nur für Timelapse-GUI)

## Installation

```bash
sudo apt update
sudo apt install -y python3 python3-venv python3-pip gphoto2 ffmpeg
mkdir -p /home/dreas/photo_app
# Projektdateien nach /home/dreas/photo_app kopieren
cd /home/dreas/photo_app
python3 -m venv venv
./venv/bin/pip install --upgrade pip
./venv/bin/pip install -r requirements.txt
```

Kamera vor dem Start testen:

```bash
gphoto2 --auto-detect
gphoto2 --summary
```

Falls ein Desktopdienst die Kamera exklusiv beansprucht, muss die automatische GVFS-PTP-Einbindung deaktiviert werden. Nicht pauschal Systempakete entfernen, wenn andere Desktop-Funktionen benötigt werden.

## Manueller Start

```bash
cd /home/dreas/photo_app
./venv/bin/python app.py
```

Aufruf: `http://<RASPBERRY-PI-IP>:5000`

## systemd Autostart (User-Service)

```bash
mkdir -p ~/.config/systemd/user
cp systemd/photo_app.service ~/.config/systemd/user/
systemctl --user daemon-reload
systemctl --user enable --now photo_app.service
sudo loginctl enable-linger dreas
```

Status und Logs:

```bash
systemctl --user status photo_app.service
journalctl --user -u photo_app.service -n 100 --no-pager
```

## Timelapse-GUI (optional)

Die Inhalte aus `timelapse_gui/` nach `/home/dreas/timelapse_gui/` kopieren. Eigenes venv erstellen und Flask installieren:

```bash
cd /home/dreas/timelapse_gui
python3 -m venv venv
./venv/bin/pip install Flask
```

Service einrichten:

```bash
cp /home/dreas/photo_app/systemd/timelapse_gui.service ~/.config/systemd/user/
systemctl --user daemon-reload
```

Nur `photo_app.service` beim Boot aktivieren. `timelapse_gui.service` nicht enable'n, wenn beim Boot immer die Foto-App starten soll.

## App-Umschaltung

`switch_app.sh` muss auf dem Pi an einem festen Ort liegen und ausführbar sein:

```bash
sudo install -m 755 scripts/switch_app.sh /usr/local/bin/switch_app.sh
```

Beide Apps rufen `/usr/local/bin/switch_app.sh` auf. Wenn du einen anderen Speicherort verwendest, passe den Pfad in beiden Dateien an. Für `photo_app` kann der Pfad zusätzlich über `SWITCH_SCRIPT` gesetzt werden.

Für die Umschaltung über `systemd --user` muss der Flask-Benutzer Zugriff auf seinen User-Systemd-Manager haben. Beide Apps müssen User-Services sein. Beide Services dürfen `Restart=on-failure` verwenden, nicht `Restart=always`.

## Speicherorte

Standardmäßig: `static/photos/` im Projekt. USB-Ziel: `/media/usb/photos`, sofern `/media/usb` tatsächlich eingehängt ist.

Optional per Environment überschreibbar:

- `PHOTO_DIR`
- `PHOTO_CONFIG`
- `PHOTO_USB_MOUNT`
- `PHOTO_PORT`
- `CAMERA_TIMEOUT`

## Sicherheitshinweise vor Veröffentlichung

Diese App ist für ein vertrauenswürdiges lokales Netzwerk gedacht. Sie enthält standardmäßig keine Anmeldung und sollte nicht direkt ins Internet freigegeben werden. Für Fernzugriff VPN oder Reverse Proxy mit Authentifizierung verwenden.

Ein grundlegender CSRF-Schutz ist enthalten: POST-Anfragen mit einem `Origin`- oder `Referer`-Header, der nicht zum aufgerufenen Host passt, werden mit HTTP 403 abgelehnt. Anfragen ohne diese Header (z. B. Skripte oder `curl`) sind weiterhin möglich. Vor einem öffentlichen Betrieb sind zusätzlich Benutzeranmeldung und HTTPS (ggf. über einen Reverse Proxy) sowie ein vollständiger CSRF-Token-Schutz (z. B. Flask-WTF `CSRFProtect`) zu ergänzen.

## GitHub veröffentlichen

```bash
git init
git add .
git commit -m "Initial release: Canon Camera Control"
git branch -M main
git remote add origin https://github.com/Zellberg/CCC--Canon-Camera-Control.git
git push -u origin main
```

Wenn das Repository bereits Commits enthält, zuerst `git pull --rebase origin main` ausführen und Konflikte lösen. Nicht blind `--force` verwenden.

## Hinweis

Die Software ist ein unabhängiges Community-Projekt und steht in keiner Verbindung zu Canon. Kamerakompatibilität hängt von Modell, Firmware und gphoto2-Version ab.
