#!/usr/bin/env bash
# Run inside the Sprite, from the repo folder: bash scripts/setup_sprite.sh
set -euo pipefail
cd "$(dirname "$0")/.."

if ! command -v ffmpeg >/dev/null || ! python3 -c "import ensurepip" 2>/dev/null; then
  sudo apt-get update -qq
  sudo apt-get install -y -qq --no-install-recommends ffmpeg python3-venv
fi
python3 -m venv .venv
.venv/bin/pip install -q -r requirements.txt

# Stop here if a connector is missing or does not work.
.venv/bin/python -m agent.doctor

if sprite-env service --help >/dev/null 2>&1; then
  sprite-env service register lecturedeck --port 8080 --protocol http --restart always \
    -- /bin/sh -c "cd '$PWD' && exec .venv/bin/python -u -m agent.main"
  sprite-env service restart lecturedeck >/dev/null      # pick up new code when run again
else   # Sprites 1
  sprite-env services create lecturedeck --cmd /bin/sh \
    --args "-c,cd '$PWD' && exec .venv/bin/python -u -m agent.main" --http-port 8080
fi

for _ in $(seq 30); do
  if curl -fsS http://localhost:8080/api/health; then echo; echo "LectureDeck is running."; exit 0; fi
  sleep 1
done
echo "The service did not answer on port 8080. See: sprite-env service logs lecturedeck" >&2
exit 1
