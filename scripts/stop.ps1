# Stop what scripts\start.ps1 started.
. (Join-Path $PSScriptRoot '_python.ps1')
$py = Get-VenvPython
& $py (Join-Path $PSScriptRoot 'manage.py') stop @args
exit $LASTEXITCODE
