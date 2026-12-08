# Check Python, Node, Ollama and its models, the database, ports, and give fixes.
. (Join-Path $PSScriptRoot '_python.ps1')
$py = Get-VenvPython
& $py (Join-Path $PSScriptRoot 'manage.py') doctor @args
exit $LASTEXITCODE
