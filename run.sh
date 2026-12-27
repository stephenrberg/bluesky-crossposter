#!/bin/bash

if [ "$1" != "--poll" ] && [ "$(printf '%s' "${ENABLE_PREVIEW_UI:-false}" | tr '[:upper:]' '[:lower:]')" = "true" ]; then
  exec python preview_server.py
fi

BASE_DELAY=300
while :; do
  python run.py
  VARIANCE=$(( (RANDOM % 121) - 60 ))
  SLEEP_SECS=$(( BASE_DELAY + VARIANCE ))
  sleep $SLEEP_SECS
done