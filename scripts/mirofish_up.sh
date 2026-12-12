#!/usr/bin/env bash
# Start MiroFish (AGPL-3.0) as a SEPARATE service for Darwin Studio's MiroFish judge.
# We never copy MiroFish code into our repo: it is cloned into vendor/ (gitignored) and
# run unmodified; we only call its HTTP API and edit its simulation_config.json data file.
#
# Required env (export before running; never committed, never echoed):
#   MIROFISH_LLM_API_KEY    OpenAI-compatible key; the model MUST support OpenAI tool calling
#   ZEP_API_KEY             Zep Cloud key (MiroFish refuses to boot without it)
# Optional:
#   MIROFISH_LLM_BASE_URL   default https://api.openai.com/v1
#   MIROFISH_LLM_MODEL      default gpt-4o-mini
#   MIROFISH_REF            git ref to check out (research note verified commit 7657031)
#   MIROFISH_MODE           docker (default) | source
set -euo pipefail

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
DIR="$ROOT/vendor/MiroFish"
REF="${MIROFISH_REF:-7657031ac01184afe2cb220f5ee3545573b5e843}"
MODE="${MIROFISH_MODE:-docker}"

missing=0
for v in MIROFISH_LLM_API_KEY ZEP_API_KEY; do
  if [ -z "${!v:-}" ]; then echo "ERROR: $v is not set" >&2; missing=1; fi
done
[ "$missing" = 0 ] || { echo "See docs/MIROFISH.md for how to obtain the keys." >&2; exit 1; }

mkdir -p "$ROOT/vendor"
if [ ! -d "$DIR/.git" ]; then
  echo "Cloning MiroFish into $DIR ..."
  git clone https://github.com/666ghj/MiroFish.git "$DIR"
fi
( cd "$DIR" && git fetch --quiet origin || true; git checkout --quiet "$REF" 2>/dev/null || echo "WARN: could not check out $REF; using current HEAD" )

# Write MiroFish's .env without echoing secrets (umask keeps it private).
umask 077
{
  echo "LLM_API_KEY=${MIROFISH_LLM_API_KEY}"
  echo "LLM_BASE_URL=${MIROFISH_LLM_BASE_URL:-https://api.openai.com/v1}"
  echo "LLM_MODEL_NAME=${MIROFISH_LLM_MODEL:-gpt-4o-mini}"
  echo "ZEP_API_KEY=${ZEP_API_KEY}"
  echo "OASIS_DEFAULT_MAX_ROUNDS=${MIROFISH_ROUNDS:-6}"
  # LLM_BOOST_* deliberately omitted (MiroFish .env.example: omit entirely if unused)
} > "$DIR/.env"
echo "Wrote $DIR/.env (secrets not shown)."

mkdir -p "$DIR/backend/uploads"
if [ "$MODE" = "docker" ]; then
  ( cd "$DIR" && docker compose up -d )
else
  echo "Starting from source (backend only) in the background; log: $DIR/backend.log"
  ( cd "$DIR/backend" && nohup uv run python run.py > "$DIR/backend.log" 2>&1 & )
fi

URL="http://localhost:5001"
echo -n "Waiting for $URL/health "
for _ in $(seq 1 60); do
  if curl -fsS -H 'Accept-Language: en' "$URL/health" >/dev/null 2>&1; then echo " up"; break; fi
  echo -n "."; sleep 3
done

cat <<OUT

MiroFish should now be running. Export these for Darwin Studio (or put them in .env):

  export MIROFISH_URL=$URL
  export MIROFISH_DATA_DIR=$DIR/backend/uploads
  export MIROFISH_ROUNDS=${MIROFISH_ROUNDS:-6}
  export MIROFISH_TIMEOUT_S=300

Note: docker writes uploads as root; if Darwin cannot write simulation_config.json run
  sudo chown -R "\$(id -u):\$(id -g)" "$DIR/backend/uploads"
OUT
