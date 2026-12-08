# Optional: download the fine-tuned models from Hugging Face and register them in Ollama.
#   scripts\pull-finetuned.ps1 [--only interview-chat] [--repo someone/ai-mock-interview-models]
. (Join-Path $PSScriptRoot '_python.ps1')
$py = Get-VenvPython
Push-Location $Root
& $py -m finetune.pull_hf @args
$code = $LASTEXITCODE
Pop-Location
exit $code
