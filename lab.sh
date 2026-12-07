#!/usr/bin/env bash
# Gateway Labs helper for macOS, Linux and Windows (WSL / Git Bash). Windows PowerShell users: .\lab.ps1
# usage: ./lab.sh [setup|up|down|urls|providers|selftest|doctor|guide|logs|status|reset]
set -euo pipefail
cd "$(dirname "$0")"

TUNNELS=(frontend agent model-alpha model-beta model-gamma)

die() { echo "error: $*" >&2; exit 1; }
rand() { LC_ALL=C tr -dc 'a-zA-Z0-9' </dev/urandom 2>/dev/null | head -c "${1:-24}" || true; }
envget() { [[ -f .env ]] && grep -E "^$1=" .env | tail -1 | cut -d= -f2- | tr -d '\r' || true; }

compose() {
  if docker compose version >/dev/null 2>&1; then docker compose "$@"
  else die "Docker Compose v2 is required ('docker compose'). Install or update Docker Desktop / docker-compose-plugin."; fi
}

preflight() {
  command -v docker >/dev/null 2>&1 || die "docker not found. Install Docker Desktop (macOS/Windows) or Docker Engine (Linux)."
  docker info >/dev/null 2>&1 || die "the Docker daemon is not running (start Docker Desktop, or 'sudo systemctl start docker')."
  docker compose version >/dev/null 2>&1 || die "Docker Compose v2 is required ('docker compose')."
}

setup() {
  if [[ -f .env ]]; then echo ".env exists - keeping it"; return; fi
  [[ -f .env.example ]] || die ".env.example is missing"
  local code admin model lab
  code=$(rand 10); lab=$(rand 24); admin=$(rand 32); model=$(rand 32)
  [[ ${#admin} -eq 32 ]] || die "could not generate random secrets"
  sed -e "s/^LAB_ACCESS_CODE=.*/LAB_ACCESS_CODE=${code}/" \
      -e "s/^LAB_API_KEY=.*/LAB_API_KEY=sk-quilr-lab-${lab}/" \
      -e "s/^ADMIN_TOKEN=.*/ADMIN_TOKEN=${admin}/" \
      -e "s/^MODEL_API_KEY=.*/MODEL_API_KEY=sk-model-${model}/" .env.example > .env
  chmod 600 .env 2>/dev/null || true
  echo "Created .env with fresh secrets."
}

tunnel() { compose logs "tunnel-$1" 2>/dev/null | grep -oE 'https://[a-z0-9-]+\.trycloudflare\.com' | tail -1 || true; }

wait_tunnels() {
  echo -n "Waiting for Cloudflare tunnels"
  for _ in $(seq 1 45); do
    local missing=0
    for t in "${TUNNELS[@]}"; do [[ -n "$(tunnel "$t")" ]] || missing=1; done
    [[ $missing -eq 0 ]] && { echo " ready"; return; }
    echo -n "."; sleep 2
  done
  echo " some tunnels are still pending (run ./lab.sh urls again in a minute)"
}

urls() {
  echo "Local:       http://localhost:$(envget FRONTEND_PORT | grep . || echo 8080)"
  for t in "${TUNNELS[@]}"; do printf "%-12s %s\n" "$t" "$(tunnel "$t" | grep . || echo '(pending)')"; done
  echo "Access code: $(envget LAB_ACCESS_CODE)"
}

providers() {
  echo "Register these as OpenAI-compatible providers in Quilr AI (LLM Gateway > Providers),"
  echo "then add them to the gateway-labs-core and gateway-labs-protect apps:"
  echo
  printf "%-14s %-56s %s\n" "label" "base URL" "models"
  printf "%-14s %-56s %s\n" "alpha_primary" "$(tunnel model-alpha)/v1" "aurora-large, aurora-mini"
  printf "%-14s %-56s %s\n" "beta_primary"  "$(tunnel model-beta)/v1"  "nebula-pro, nebula-pro-2025-06-01, nebula-code"
  printf "%-14s %-56s %s\n" "gamma_local"   "$(tunnel model-gamma)/v1" "halo-7b, halo-7b-preview"
  echo
  echo "API key for all three: $(envget MODEL_API_KEY)"
  echo "Quick-tunnel URLs change on every restart - update the providers if you restart the tunnels."
}

selftest() {
  # Proves the harness works end to end against the bundled simulator. Says nothing about Quilr AI.
  compose --profile selftest up -d --build --wait gateway
  local rc=0
  compose --profile selftest run --rm --no-deps \
    -e QUILR_BASE_URL=http://gateway:8000 -e QUILR_API_KEY="$(envget LAB_API_KEY)" -e QUILR_API_KEY_PROTECT= \
    -e SETTINGS_PATH=/tmp/selftest-settings.json agent python selftest.py "$@" || rc=$?
  compose --profile selftest stop gateway >/dev/null
  return $rc
}

doctor() {
  local ok=1
  check() { if eval "$2" >/dev/null 2>&1; then echo "  ok    $1"; else echo "  FAIL  $1${3:+ - $3}"; ok=0; fi; }
  echo "Gateway Labs doctor"
  check "docker installed" "command -v docker" "install Docker Desktop / Docker Engine"
  check "docker daemon running" "docker info" "start Docker"
  check "docker compose v2" "docker compose version"
  check ".env present" "test -f .env" "run ./lab.sh setup"
  for v in FRONTEND_PORT:8080 AGENT_PORT:8100 MODEL_ALPHA_PORT:8301 MODEL_BETA_PORT:8302 MODEL_GAMMA_PORT:8303; do
    local name=${v%%:*} port; port=$(envget "$name" | grep . || echo "${v##*:}")
    if compose ps --status running -q 2>/dev/null | grep -q .; then continue; fi
    check "port $port free ($name)" "! (exec 3<>/dev/tcp/127.0.0.1/$port) 2>/dev/null" "set $name in .env to another port"
  done
  check "outbound HTTPS to Cloudflare" "curl -fsS -m 8 -o /dev/null https://www.cloudflare.com/cdn-cgi/trace" "tunnels need outbound HTTPS (port 443)"
  local qb; qb=$(envget QUILR_BASE_URL | grep . || echo https://guardrails.us.quilr.ai)
  check "Quilr AI region reachable ($qb)" "curl -sS -m 8 -o /dev/null $qb" "check QUILR_BASE_URL / proxy"
  [[ $ok -eq 1 ]] && echo "All checks passed." || { echo "Fix the failed checks above."; return 1; }
}

guide() {
  # Rebuilds docs/*.pdf, docs/*.md and README.md inside a container: no local Python needed.
  docker run --rm --user "$(id -u):$(id -g)" -e HOME=/tmp -e PYTHONPATH=/tmp/py -v "$PWD:/lab" -w /lab python:3.12-slim \
    sh -c "pip install -q --disable-pip-version-check --target /tmp/py -r docs/requirements.txt && python docs/build_lab_guide.py"
}

cmd="${1:-up}"
case "$cmd" in
  setup|up|down|selftest|logs|status|reset|guide|urls|providers) preflight ;;
esac
case "$cmd" in
  setup) setup ;;
  up) setup; compose up -d --build --remove-orphans; wait_tunnels; urls; echo; providers ;;
  down) compose --profile selftest down ;;
  urls) urls ;;
  providers) providers ;;
  selftest) selftest "${@:2}" ;;
  doctor) doctor ;;
  guide) guide ;;
  logs) compose logs -f --tail=100 "${@:2}" ;;
  status) compose ps ;;
  reset) compose --profile selftest down -v ;;
  *) echo "usage: $0 setup|up|down|urls|providers|selftest [lab|mission...]|doctor|guide|logs [svc]|status|reset"; exit 1 ;;
esac
