#!/bin/bash
# Launch vLLM server with configurable model, port, tensor-parallel, and max-model-len
#
# Usage:
#   bash scripts/start_vllm_mgpus.sh                                          # defaults
#   bash scripts/start_vllm_mgpus.sh --port 8001                              # custom port
#   bash scripts/start_vllm_mgpus.sh --model Qwen/Qwen2-VL-72B --tp 8        # custom model
#   bash scripts/start_vllm_mgpus.sh --model X --tp 4 --max-model-len 65536  # all flags
#   CUDA_VISIBLE_DEVICES=0,1,2,3 bash scripts/start_vllm_mgpus.sh            # env var override
#
# Flags override env vars; env vars override built-in defaults.
#
# SLURM example:
#   srun --gres=gpu:a100:4 --mem=200G --time=4:00:00 bash scripts/start_vllm_mgpus.sh --tp 4

set -e

# Built-in defaults (overridable by env vars or flags)
MODEL="${MODEL:-OpenGVLab/InternVL3-38B}"
PORT="${PORT:-8000}"
TP="${TP:-4}"
MAX_MODEL_LEN="${MAX_MODEL_LEN:-32768}"

# Parse named CLI arguments
while [[ $# -gt 0 ]]; do
    case "$1" in
        --model)        MODEL="$2";         shift 2 ;;
        --port)         PORT="$2";          shift 2 ;;
        --tp)           TP="$2";            shift 2 ;;
        --max-model-len) MAX_MODEL_LEN="$2"; shift 2 ;;
        *)              break ;;  # pass remaining args to vllm
    esac
done

echo "Starting vLLM server..."
echo "  Model: ${MODEL}"
echo "  Tensor Parallel: ${TP}"
echo "  Max Model Len: ${MAX_MODEL_LEN}"
echo "  Port: ${PORT}"

export LD_LIBRARY_PATH=$CONDA_PREFIX/lib:$LD_LIBRARY_PATH
# NOTE: do NOT put `# comment \` lines inside the multi-line `python ...`
# call below — bash treats the comment as a comment but ALSO terminates
# the line-continuation, so the next line `"$@"` gets parsed as a new
# command. Result: extra flags from "$@" (e.g. --trust-remote-code) get
# executed by bash as commands and bash exits with "command not found"
# *while vLLM is still booting*, producing a confusing failure.
python -m vllm.entrypoints.openai.api_server \
    --model "${MODEL}" \
    --tensor-parallel-size "${TP}" \
    --trust-remote-code \
    --max-model-len "${MAX_MODEL_LEN}" \
    --port "${PORT}" \
    "$@"
