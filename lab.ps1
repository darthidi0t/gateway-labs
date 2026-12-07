# Gateway Labs helper for Windows PowerShell 5.1+ / PowerShell 7 (also works on macOS/Linux with pwsh).
# usage: .\lab.ps1 [setup|up|down|urls|providers|selftest|doctor|guide|logs|status|reset]
# If scripts are blocked:  powershell -ExecutionPolicy Bypass -File .\lab.ps1 up
param([Parameter(Position = 0)][string]$Command = "up", [Parameter(ValueFromRemainingArguments = $true)][string[]]$Rest = @())
$ErrorActionPreference = "Stop"
Set-Location -LiteralPath $PSScriptRoot
$Tunnels = "frontend", "agent", "model-alpha", "model-beta", "model-gamma"

function Die($msg) { Write-Host "error: $msg" -ForegroundColor Red; exit 1 }
function Rand([int]$n = 24) {
  $chars = [char[]]"abcdefghijklmnopqrstuvwxyzABCDEFGHIJKLMNOPQRSTUVWXYZ0123456789"
  $rng = [System.Security.Cryptography.RandomNumberGenerator]::Create()
  $bytes = New-Object byte[] $n; $rng.GetBytes($bytes)
  -join ($bytes | ForEach-Object { $chars[$_ % $chars.Length] })
}
function EnvGet($name, $default = "") {
  if (Test-Path .env) {
    $line = Get-Content .env | Where-Object { $_ -match "^$name=" } | Select-Object -Last 1
    if ($line) { $v = ($line -split "=", 2)[1].Trim(); if ($v) { return $v } }
  }
  return $default
}
function Preflight {
  if (-not (Get-Command docker -ErrorAction SilentlyContinue)) { Die "docker not found. Install Docker Desktop." }
  docker info *> $null; if ($LASTEXITCODE -ne 0) { Die "the Docker daemon is not running (start Docker Desktop)." }
  docker compose version *> $null; if ($LASTEXITCODE -ne 0) { Die "Docker Compose v2 is required ('docker compose')." }
}
function Setup {
  if (Test-Path .env) { Write-Host ".env exists - keeping it"; return }
  $t = Get-Content .env.example
  $t = $t -replace "^LAB_ACCESS_CODE=.*", "LAB_ACCESS_CODE=$(Rand 10)"
  $t = $t -replace "^LAB_API_KEY=.*", "LAB_API_KEY=sk-quilr-lab-$(Rand 24)"
  $t = $t -replace "^ADMIN_TOKEN=.*", "ADMIN_TOKEN=$(Rand 32)"
  $t = $t -replace "^MODEL_API_KEY=.*", "MODEL_API_KEY=sk-model-$(Rand 32)"
  # LF line endings + no BOM so docker compose reads it the same on every OS
  [System.IO.File]::WriteAllText((Join-Path $PSScriptRoot ".env"), (($t -join "`n") + "`n"))
  Write-Host "Created .env with fresh secrets."
}
function Tunnel($name) {
  $m = (docker compose logs "tunnel-$name" 2>$null | Select-String -Pattern "https://[a-z0-9-]+\.trycloudflare\.com" -AllMatches |
      ForEach-Object { $_.Matches } | ForEach-Object { $_.Value } | Select-Object -Last 1)
  if ($m) { return $m } else { return "" }
}
function WaitTunnels {
  Write-Host -NoNewline "Waiting for Cloudflare tunnels"
  for ($i = 0; $i -lt 45; $i++) {
    if (-not ($Tunnels | Where-Object { -not (Tunnel $_) })) { Write-Host " ready"; return }
    Write-Host -NoNewline "."; Start-Sleep -Seconds 2
  }
  Write-Host " some tunnels are still pending (run .\lab.ps1 urls again in a minute)"
}
function Urls {
  Write-Host ("Local:       http://localhost:" + (EnvGet FRONTEND_PORT 8080))
  foreach ($t in $Tunnels) { $u = Tunnel $t; if (-not $u) { $u = "(pending)" }; Write-Host ("{0,-12} {1}" -f $t, $u) }
  Write-Host ("Access code: " + (EnvGet LAB_ACCESS_CODE))
}
function Providers {
  Write-Host "Register these as OpenAI-compatible providers in Quilr AI (LLM Gateway > Providers),"
  Write-Host "then add them to the gateway-labs-core and gateway-labs-protect apps:`n"
  $f = "{0,-14} {1,-56} {2}"
  Write-Host ($f -f "label", "base URL", "models")
  Write-Host ($f -f "alpha_primary", "$(Tunnel model-alpha)/v1", "aurora-large, aurora-mini")
  Write-Host ($f -f "beta_primary", "$(Tunnel model-beta)/v1", "nebula-pro, nebula-pro-2025-06-01, nebula-code")
  Write-Host ($f -f "gamma_local", "$(Tunnel model-gamma)/v1", "halo-7b, halo-7b-preview")
  Write-Host ("`nAPI key for all three: " + (EnvGet MODEL_API_KEY))
  Write-Host "Quick-tunnel URLs change on every restart - update the providers if you restart the tunnels."
}
function Selftest {
  docker compose --profile selftest up -d --build --wait gateway
  docker compose --profile selftest run --rm --no-deps -e QUILR_BASE_URL=http://gateway:8000 `
    -e "QUILR_API_KEY=$(EnvGet LAB_API_KEY)" -e QUILR_API_KEY_PROTECT= -e SETTINGS_PATH=/tmp/selftest-settings.json `
    agent python selftest.py @Rest
  $rc = $LASTEXITCODE
  docker compose --profile selftest stop gateway *> $null
  exit $rc
}
function Doctor {
  $script:ok = $true
  function Check($label, [scriptblock]$test, $hint) {
    $r = $false; try { $r = & $test } catch { $r = $false }
    if ($r) { Write-Host "  ok    $label" } else { Write-Host "  FAIL  $label - $hint" -ForegroundColor Yellow; $script:ok = $false }
  }
  Write-Host "Gateway Labs doctor"
  Check "docker installed" { [bool](Get-Command docker -ErrorAction SilentlyContinue) } "install Docker Desktop"
  Check "docker daemon running" { docker info *> $null; $LASTEXITCODE -eq 0 } "start Docker Desktop"
  Check "docker compose v2" { docker compose version *> $null; $LASTEXITCODE -eq 0 } "update Docker Desktop"
  Check ".env present" { Test-Path .env } "run .\lab.ps1 setup"
  $running = [bool](docker compose ps --status running -q 2>$null)
  if (-not $running) {
    foreach ($p in @(@("FRONTEND_PORT", 8080), @("AGENT_PORT", 8100), @("MODEL_ALPHA_PORT", 8301), @("MODEL_BETA_PORT", 8302), @("MODEL_GAMMA_PORT", 8303))) {
      $port = [int](EnvGet $p[0] $p[1])
      Check "port $port free ($($p[0]))" {
        $c = New-Object System.Net.Sockets.TcpClient
        try { $c.Connect("127.0.0.1", $port); $c.Close(); $false } catch { $true }
      } "set $($p[0]) in .env to another port"
    }
  }
  Check "outbound HTTPS to Cloudflare" { (Invoke-WebRequest -UseBasicParsing -TimeoutSec 8 https://www.cloudflare.com/cdn-cgi/trace).StatusCode -eq 200 } "tunnels need outbound HTTPS (443)"
  if ($script:ok) { Write-Host "All checks passed." } else { Write-Host "Fix the failed checks above."; exit 1 }
}
function Guide {
  docker run --rm -v "${PSScriptRoot}:/lab" -w /lab python:3.12-slim sh -c "pip install -q --root-user-action=ignore -r docs/requirements.txt && python docs/build_lab_guide.py"
}

if ($Command -ne "doctor") { Preflight }
switch ($Command) {
  "setup" { Setup }
  "up" { Setup; docker compose up -d --build --remove-orphans; if ($LASTEXITCODE -ne 0) { exit $LASTEXITCODE }; WaitTunnels; Urls; Write-Host ""; Providers }
  "down" { docker compose --profile selftest down }
  "urls" { Urls }
  "providers" { Providers }
  "selftest" { Selftest }
  "doctor" { Doctor }
  "guide" { Guide }
  "logs" { docker compose logs -f --tail=100 @Rest }
  "status" { docker compose ps }
  "reset" { docker compose --profile selftest down -v }
  default { Write-Host "usage: .\lab.ps1 setup|up|down|urls|providers|selftest [lab|mission...]|doctor|guide|logs [svc]|status|reset"; exit 1 }
}
