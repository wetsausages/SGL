#!/usr/bin/env bash
set -euo pipefail

APP_DIR="${APP_DIR:-/opt/sglbot}"
APP_USER="${APP_USER:-sglbot}"
APP_GROUP="${APP_GROUP:-$APP_USER}"
SERVICE_NAME="${SERVICE_NAME:-sglbot}"
PYTHON_PATH="${PYTHON_PATH:-$APP_DIR/.venv/bin/python}"
ENV_PATH="${ENV_PATH:-$APP_DIR/.env}"

if [[ "${EUID}" -ne 0 ]]; then
  echo "Run this script with sudo." >&2
  exit 1
fi

if [[ ! -d "$APP_DIR" ]]; then
  echo "App directory does not exist: $APP_DIR" >&2
  exit 1
fi

chown -R "$APP_USER:$APP_GROUP" "$APP_DIR"
find "$APP_DIR" -type d -exec chmod 755 {} \;
find "$APP_DIR" -type f -exec chmod 644 {} \;

if [[ -f "$ENV_PATH" ]]; then
  chmod 600 "$ENV_PATH"
fi

if [[ -f "$PYTHON_PATH" ]]; then
  chmod +x "$PYTHON_PATH"
else
  echo "Python executable not found: $PYTHON_PATH" >&2
  exit 1
fi

systemctl restart "$SERVICE_NAME"
echo "Restarted $SERVICE_NAME. Following logs; press Ctrl+C to stop."
exec journalctl -u "$SERVICE_NAME" -f
