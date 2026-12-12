#!/usr/bin/env bash
# Runs ON the EC2 (sent by .github/workflows/cd.yml over SSH): deploy one commit.
#   bash -s <commit-sha> < deploy/deploy.sh
# Assumes the repo is cloned at ~/Driveops and ~/Driveops/.env is filled in (docs/deploy.md).
set -euo pipefail
SHA="$1"
cd ~/Driveops

echo "== code: $SHA"
git fetch --quiet origin main
git checkout --quiet --detach "$SHA"   # exactly the commit CI tested

echo "== build and start (waits for every healthcheck)"
docker compose up -d --build --wait --wait-timeout 180

echo "== incident memory: load runbooks and past cases (already loaded ones are skipped)"
# A RAGFlow problem must not fail the deploy: investigations still work, only without memory.
# "< /dev/null": this script itself arrives on stdin (ssh ... bash -s < deploy.sh), and
# "exec -T" would read the rest of it, so the smoke test below silently never ran.
docker compose exec -T analyzer python -c "
import urllib.request
r = urllib.request.Request('http://localhost:8000/knowledge/seed', method='POST')
print(urllib.request.urlopen(r, timeout=120).read().decode())
" < /dev/null || echo "WARNING: memory seed failed (is RAGFlow up and RAGFLOW_API_KEY set?)"

echo "== smoke test"
docker compose exec -T cases python - < deploy/smoke.py

echo "== clean old images"
docker image prune -f > /dev/null
echo "deployed $SHA"
