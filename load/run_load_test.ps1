<#
Run the k6 load test against a throwaway copy of the API (docs/SCALING.md):
  - the fake model server (tests/fake_llm_server.py) on port 11998: no Groq, no GPU, no Ollama
  - the API on port 8001 with a NEW SQLite database in a temporary folder: never the study database
  - METRICS_ENABLED=1, so server-side latency per route is saved next to the k6 summary
Both run at below-normal CPU priority. Everything is stopped and the folder deleted at the end.

  .\load\run_load_test.ps1 [-Levels 10,25,50] [-Duration 60s] [-Python path\to\python.exe] [-K6 path\to\k6.exe] [-LlmDelayMs 0]
#>
param([int[]]$Levels = @(10, 25, 50), [string]$Duration = "60s", [string]$Python = "python", [string]$K6 = "k6", [int]$LlmDelayMs = 0,
      [int]$ApiPort = 8001, [int]$LlmPort = 11998)
$ErrorActionPreference = "Stop"
$root = Split-Path -Parent $PSScriptRoot
$tmp = Join-Path ([IO.Path]::GetTempPath()) ("loadtest-" + [guid]::NewGuid().ToString("N").Substring(0, 8))
New-Item -ItemType Directory -Path $tmp | Out-Null
$results = Join-Path $PSScriptRoot "results"
New-Item -ItemType Directory -Force -Path $results | Out-Null
$procs = @()
try {
    $env:FAKE_LLM_PORT = "$LlmPort"
    $env:FAKE_LLM_DELAY_MS = "$LlmDelayMs"
    $llm = Start-Process -FilePath $Python -ArgumentList "tests/fake_llm_server.py" -WorkingDirectory $root `
        -PassThru -WindowStyle Hidden -RedirectStandardError "$tmp\llm.err"
    $procs += $llm

    # The API sees only these settings (real environment variables win over .env files).
    $env:DATABASE_URL = "sqlite+aiosqlite:///$($tmp.Replace([char]92, [char]47))/load.db"
    $env:STORAGE_DIR = "$tmp\storage"
    $env:JWT_SECRET = "load-test-" + ("x" * 40)
    $env:REDIS_URL = ""
    $env:OLLAMA_BASE_URL = "http://127.0.0.1:$LlmPort/v1"
    $env:MODELS_CONFIG = "$root\config\models.yaml"
    $env:LLM_CHAT_MODEL = ""; $env:LLM_QGEN_MODEL = ""; $env:LLM_JUDGE_MODEL = ""; $env:LLM_EMBED_MODEL = ""
    $env:GROQ_API_KEY = ""; $env:OPENAI_API_KEY = ""; $env:GEMINI_API_KEY = ""; $env:ANTHROPIC_API_KEY = ""
    $env:METRICS_ENABLED = "1"
    $env:STUDY_MODE = "0"
    $env:AUTH_RATE_PER_MINUTE = "100000"      # every virtual user signs up from 127.0.0.1
    $env:LLM_RATE_PER_MINUTE = "100000"
    $api = Start-Process -FilePath $Python -ArgumentList "-m", "uvicorn", "app.main:app", "--host", "127.0.0.1", "--port", "$ApiPort" `
        -WorkingDirectory "$root\apps\api" -PassThru -WindowStyle Hidden -RedirectStandardError "$tmp\api.err"
    $procs += $api
    foreach ($p in $procs) { try { $p.PriorityClass = "BelowNormal" } catch {} }

    $ok = $false
    for ($i = 0; $i -lt 60; $i++) {
        try { Invoke-RestMethod "http://127.0.0.1:$ApiPort/health" | Out-Null; $ok = $true; break } catch { Start-Sleep 1 }
    }
    if (-not $ok) { Get-Content "$tmp\api.err" -Tail 30; throw "The API did not start." }

    $summaries = @()
    foreach ($vus in $Levels) {
        $out = "$results\k6_summary_$vus.json"
        $ErrorActionPreference = "Continue"      # k6 writes request warnings to stderr; they are results, not failures
        & $K6 run --quiet -e API="http://127.0.0.1:$ApiPort" -e VUS=$vus -e DURATION=$Duration --summary-export $out "$PSScriptRoot\k6_interview.js"
        $ErrorActionPreference = "Stop"
        $summaries += $out
        Start-Sleep 10      # let the background scoring catch up between levels
    }
    Invoke-WebRequest "http://127.0.0.1:$ApiPort/metrics" -UseBasicParsing | Select-Object -ExpandProperty Content |
        Set-Content -Path "$results\server_metrics.txt" -Encoding utf8
    & $Python "$PSScriptRoot\summarise.py" --metrics "$results\server_metrics.txt" --out "$results\k6_report.md" @summaries
} finally {
    foreach ($p in $procs) { if ($p -and -not $p.HasExited) { Stop-Process -Id $p.Id -Force } }
    # Keep the API's errors (tracebacks only, not the access log) for the report.
    if (Test-Path "$tmp\api.err") {
        Get-Content "$tmp\api.err" | Where-Object { $_ -notmatch '^INFO:' } | Set-Content "$results\api_errors.log" -Encoding utf8
    }
    Start-Sleep 1
    Remove-Item -Recurse -Force $tmp -ErrorAction SilentlyContinue
}
