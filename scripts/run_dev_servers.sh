#!/usr/bin/env bash
# Runs both dev servers for the React + FastAPI setup:
#   - the FastAPI backend (port 8765, HTTPS)
#   - the Vite React dev server (port 5173, proxies /api/ to FastAPI)
# Ctrl+C stops both.
#
# Invokes the hungryhungry conda env's binaries directly by path rather than
# via `conda run` - `conda run` uses a shared temp activation file on
# Windows, which races when two instances launch concurrently.
set -euo pipefail
cd "$(dirname "$0")/.."

CONDA_BASE="$(conda info --base)"
ENV_DIR="$CONDA_BASE/envs/hungryhungry"
PYTHON="$ENV_DIR/python.exe"

if [ ! -f "$PYTHON" ]; then
    echo "Could not find $PYTHON - has 'conda env create -f environment.yml' been run?"
    exit 1
fi

CERT="data/certs/localhost-cert.pem"
KEY="data/certs/localhost-key.pem"
if [ ! -f "$CERT" ] || [ ! -f "$KEY" ]; then
    echo "Missing $CERT / $KEY - see docs/setup_plaid.md to generate the self-signed cert"
    echo "(required because Plaid's OAuth redirect_uri must be HTTPS, even for localhost)."
    exit 1
fi

cleanup() {
    echo ""
    echo "Stopping servers..."
    kill "${UVICORN_PID:-}" "${VITE_PID:-}" 2>/dev/null || true
}
trap cleanup EXIT INT TERM

echo "Starting FastAPI backend on https://localhost:8765 ..."
"$PYTHON" -m uvicorn hungryhungry.api.app:app --port 8765 \
    --ssl-certfile "$CERT" --ssl-keyfile "$KEY" --reload &
UVICORN_PID=$!

echo "Starting Vite dev server on http://localhost:5173 ..."
cd frontend && npx vite &
VITE_PID=$!
cd ..

wait -n "$UVICORN_PID" "$VITE_PID"
