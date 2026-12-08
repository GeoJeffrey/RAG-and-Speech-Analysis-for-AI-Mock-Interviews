# Install everything and prepare the app (safe to run again).
#   scripts\setup.ps1 [--profile auto|cpu|gpu6|api] [--skip-models] [--skip-web]
. (Join-Path $PSScriptRoot '_python.ps1')
$py = Get-VenvPython -Create
& $py (Join-Path $PSScriptRoot 'manage.py') setup @args
exit $LASTEXITCODE
