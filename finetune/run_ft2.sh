#!/usr/bin/env bash
# Train, export and compare the interviewer and embedding models; one log line per step.
cd "$(dirname "$0")/.."
export PATH="/d/Tools/Ollama:$PATH" TMP=D:/Tools/ft-cache/tmp TEMP=D:/Tools/ft-cache/tmp HF_HOME=D:/Tools/ft-cache/hf HF_HUB_DISABLE_XET=1 PYTHONIOENCODING=utf-8
PY=finetune/.venv/Scripts/python.exe
LOG=finetune/run_ft2.log
step() {
  name=$1; shift
  echo "$(date '+%F %T')  START $name" >> $LOG
  "$@" > "finetune/run_ft2.$name.log" 2>&1
  code=$?
  echo "$(date '+%F %T')  END   $name: exit $code" >> $LOG
  return $code
}
[ -f finetune/out/chat-1.5b/adapter/adapter_model.safetensors ] || step train_chat $PY -m finetune.train_chat || exit 1
step export_chat $PY -m finetune.export_ollama --adapter finetune/out/chat-1.5b/adapter --name interview-chat --base qwen2.5-1.5b --temperature 0.6 || exit 1
step export_chat_base $PY -m finetune.export_ollama --base-only --name interview-chat-base --base qwen2.5-1.5b --temperature 0.6 || exit 1
step train_embed $PY -m finetune.train_embed || exit 1
step retrieval_compare $PY -m eval.retrieval_compare --model base=sentence-transformers/all-MiniLM-L6-v2 --model tuned=finetune/out/embed-minilm || exit 1
step export_embed $PY -m finetune.export_embed || exit 1
echo "$(date '+%F %T')  DONE" >> $LOG
