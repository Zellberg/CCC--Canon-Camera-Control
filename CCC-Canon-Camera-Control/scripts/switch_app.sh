#!/usr/bin/env bash
set -euo pipefail
TARGET="${1:-}"
case "$TARGET" in
  photo)
    systemctl --user stop timelapse_gui.service || true
    sleep 1
    systemctl --user start photo_app.service
    ;;
  timelapse)
    systemctl --user start timelapse_gui.service
    sleep 2
    systemctl --user stop photo_app.service
    ;;
  *)
    echo "Ungültiges Ziel: $TARGET" >&2
    exit 2
    ;;
esac
