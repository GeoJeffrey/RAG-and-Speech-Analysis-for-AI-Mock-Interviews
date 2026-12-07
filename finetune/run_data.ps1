# Keeps the interviewer and embedding data builds going until both are complete (Groq API
# only, no GPU). Each pass resumes from the cache; between passes it waits an hour so Groq's
# daily limits can free up. Stops when both builds finish without hitting a limit, or at the
# deadline (Wednesday 12:00). Logged to finetune/run_data.log.
#
#   Start-Process powershell -WindowStyle Minimized -ArgumentList '-NoProfile -ExecutionPolicy Bypass -File finetune\run_data.ps1'

$ErrorActionPreference = 'Stop'
$Repo = Split-Path -Parent $PSScriptRoot
Set-Location $Repo
$Log = Join-Path $Repo 'finetune\run_data.log'
$Py = Join-Path $Repo '.venv\Scripts\python.exe'
$Deadline = Get-Date '2026-12-09 12:00'
$env:PYTHONIOENCODING = 'utf-8'

function Write-Log([string]$Message) {
    Add-Content -Path $Log -Value ("{0:yyyy-MM-dd HH:mm:ss}  {1}" -f (Get-Date), $Message) -Encoding utf8
}

function Invoke-Build([string]$Module, [string]$Name) {
    $out = Join-Path $Repo ("finetune\cache\{0}-{1:yyyyMMdd-HHmm}.log" -f $Name, (Get-Date))
    $p = Start-Process -FilePath $Py -ArgumentList '-u', '-m', $Module -WorkingDirectory $Repo -NoNewWindow -Wait -PassThru `
        -RedirectStandardOutput $out -RedirectStandardError "$out.err"
    $stats = Get-Content (Join-Path $Repo "finetune\data\$Name\stats.json") -Raw | ConvertFrom-Json
    Write-Log ("{0}: exit {1}; {2}" -f $Name, $p.ExitCode, ($stats | ConvertTo-Json -Compress -Depth 2).Substring(0, [Math]::Min(300, ($stats | ConvertTo-Json -Compress -Depth 2).Length)))
    return $stats
}

Write-Log "run_data started (PID $PID)"
while ($true) {
    $chat = Invoke-Build 'finetune.build_chat_data' 'chat'
    $embed = Invoke-Build 'finetune.build_embed_data' 'embed'
    $chatDone = -not $chat.stopped
    $embedDone = -not $embed.stopped
    if ($chatDone -and $embedDone) { Write-Log "both data builds complete"; break }
    if ((Get-Date) -gt $Deadline) { Write-Log "deadline reached: training will use what exists"; break }
    Write-Log ("waiting 60 minutes (chat complete: {0}, embeddings complete: {1})" -f $chatDone, $embedDone)
    Start-Sleep -Seconds 3600
}
Write-Log "run_data finished"
