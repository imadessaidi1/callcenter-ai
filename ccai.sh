#!/usr/bin/env sh
set -eu

COMPOSE="docker compose"
ASTERISK_CONTAINER="asterisk"

VOICEGW_HEALTH="http://127.0.0.1:9100/health"
STT_HEALTH="http://127.0.0.1:8000/health"
TTS_HEALTH="http://127.0.0.1:8001/health"

cmd="${1:-}"

help() {
  echo "Usage:"
  echo "  ./ccai.sh up       | Start all containers + run tests"
  echo "  ./ccai.sh down     | Stop all containers"
  echo "  ./ccai.sh restart  | Restart all containers + run tests"
  echo "  ./ccai.sh status   | Show compose status + Asterisk summary"
  echo "  ./ccai.sh test     | Run health checks (voice-gw + stt + tts + Asterisk)"
  exit 1
}

container_exists() {
  docker ps --format "{{.Names}}" | grep -qi "^${ASTERISK_CONTAINER}\$"
}

do_up() {
  echo "[ccai] Starting containers..."
  $COMPOSE up -d
  do_test
}

do_down() {
  echo "[ccai] Stopping containers..."
  $COMPOSE down
  echo "[ccai] Done."
}

do_restart() {
  echo "[ccai] Restarting containers..."
  $COMPOSE down
  $COMPOSE up -d
  do_test
}

do_status() {
  echo "[ccai] docker compose ps"
  $COMPOSE ps
  echo ""
  if container_exists; then
    echo "[ccai] Asterisk summary..."
    docker exec -it "$ASTERISK_CONTAINER" asterisk -rx "core show uptime"
    docker exec -it "$ASTERISK_CONTAINER" asterisk -rx "pjsip show transports"
    docker exec -it "$ASTERISK_CONTAINER" asterisk -rx "pjsip show endpoints"
  else
    echo "[ccai] WARN: container '$ASTERISK_CONTAINER' not found"
  fi
}

do_test() {
  echo ""
  echo "[ccai] Running health checks..."

  echo "[ccai] Checking voice-gateway: $VOICEGW_HEALTH"
  curl -fsS "$VOICEGW_HEALTH" >/dev/null
  echo "[ccai] OK: voice-gateway healthy"

  echo "[ccai] Checking STT: $STT_HEALTH"
  curl -fsS "$STT_HEALTH" >/dev/null
  echo "[ccai] OK: STT healthy"

  echo "[ccai] Checking TTS: $TTS_HEALTH"
  curl -fsS "$TTS_HEALTH" >/dev/null
  echo "[ccai] OK: TTS healthy"

  if container_exists; then
    echo ""
    echo "[ccai] Asterisk checks..."
    docker exec -it "$ASTERISK_CONTAINER" asterisk -rx "core show uptime"
    docker exec -it "$ASTERISK_CONTAINER" asterisk -rx "pjsip show transports"
    docker exec -it "$ASTERISK_CONTAINER" asterisk -rx "pjsip show endpoint 1001" || true
    docker exec -it "$ASTERISK_CONTAINER" asterisk -rx "pjsip show endpoint 1002" || true
    docker exec -it "$ASTERISK_CONTAINER" asterisk -rx "rtp show settings" || true
  else
    echo "[ccai] WARN: container '$ASTERISK_CONTAINER' not found -> skipping Asterisk checks"
  fi

  echo ""
  echo "[ccai] Done."
}

case "$cmd" in
  up) do_up ;;
  down) do_down ;;
  restart) do_restart ;;
  status) do_status ;;
  test) do_test ;;
  *) help ;;
esac
