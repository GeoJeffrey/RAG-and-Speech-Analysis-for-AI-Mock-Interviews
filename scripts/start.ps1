# Start the API, the worker (with REDIS_URL) and the web app; prints the addresses.
#   scripts\start.ps1 [--api-port 8000] [--web-port 3000] [--no-web]
. (Join-Path $PSScriptRoot '_python.ps1')
$py = Get-VenvPython
& $py (Join-Path $PSScriptRoot 'manage.py') start @args
exit $LASTEXITCODE
