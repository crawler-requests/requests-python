#!/usr/bin/env bash
# The CLI in one screen; every line works from a clone, no install needed.
set -e
cd "$(dirname "$0")/.."
python3 -m requests_core --version
python3 -m requests_core --profile-info firefox155 | head -8
python3 -m requests_core -v --json https://tls.peet.ws/api/all | head -4
python3 -m requests_core -X POST -H 'Content-Type: application/json' \
  -d '{"name":"requests-core"}' https://httpbin.org/post | head -8
