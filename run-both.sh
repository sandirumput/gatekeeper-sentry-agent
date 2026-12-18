#!/usr/bin/env bash
set -euo pipefail
cd "$(dirname "$0")"
test -f .env || { echo "missing .env (SENTRY_DSN, OPENROUTER_API_KEY)"; exit 1; }
set -a; . ./.env; set +a
python3 src/gatekeeper.py --mode buggy | tee runs/buggy-sentry.json
python3 src/gatekeeper.py --mode fixed | tee runs/fixed-sentry.json
