#!/bin/bash
# Long-lived vLLM server: holds Qwen2.5-VL-32B in GPU memory and serves the
# OpenAI-compatible API on port 8000. CPU-only client jobs (and ad-hoc shell
# commands) connect via the node's hostname.
#
# Why this exists: avoids per-experiment vLLM boot (~5 min × N), avoids the
# `MaxGRESPerAccount` cap when running multiple ablations in parallel
# (clients ask for 0 GPUs), and gives a single point of vLLM tuning.
#
# Usage:
#   sbatch scripts/sbatch_vllm_server.sh
#
# After it's RUNNING:
#   HOST=$(squeue -u $USER -h -o "%N" -j <jobid>)
#   export VLLM_API_BASE="http://${HOST}:8000/v1"
#   pixi run python -m src.scripts.run.run_pairwise_rrd ...   # client uses remote server
#
# The `VLLM_API_BASE` env var is honored by `src/config/settings.py` and
# overrides every `api_base` for `api_type: vllm|sglang` entries in
# `judge_model_config.yaml`.
#
# Server uses `--max-model-len 131072` so the self-Qwen synthesizer prompt
# (≈40K tokens at default sampling) fits with margin, while leaving the
# 32K-prompt pipeline well within budget.

#SBATCH --job-name=vllm-server-qwen32b
#SBATCH --partition=freecycle
#SBATCH --qos=freecycle
#SBATCH --nodes=1
#SBATCH --ntasks=1
#SBATCH --gpus-per-node=4
#SBATCH --cpus-per-task=64
#SBATCH --mem=512G
#SBATCH --time=3-00:00:00
#SBATCH --requeue
#SBATCH --signal=B:SIGTERM@90
#SBATCH --output=logs/%x-%j.out
#SBATCH --error=logs/%x-%j.err

set -euo pipefail
mkdir -p logs

cd "${SLURM_SUBMIT_DIR:-$PWD}"
export HF_HOME="${HF_HOME:-/mnt/data/u/liz0l/hf_cache}"
export PYTHONUNBUFFERED=1

MODEL="${MODEL:-Qwen/Qwen2.5-VL-32B-Instruct}"
TP="${TP:-4}"
# Default port: 8000 + (JOB_ID % 1000) so two servers landing on the same node
# don't both try to bind port 8000. Override with PORT=... at submit time.
PORT="${PORT:-$((8000 + ${SLURM_JOB_ID:-0} % 1000))}"
MAX_MODEL_LEN="${MAX_MODEL_LEN:-128000}"  # Qwen2.5-VL-32B config.json caps max_position_embeddings at 128000.
# Pixi env. `default` (vLLM 0.8.5) for Qwen2.5-VL; `nextgen` (vLLM 0.19.1)
# for Kimi-VL / Gemma-4 / Qwen3.6.
PIXI_ENV="${PIXI_ENV:-default}"
# Extra flags pass through to vllm serve (e.g. --reasoning-parser qwen3 / gemma4).
EXTRA_VLLM_FLAGS="${EXTRA_VLLM_FLAGS:-}"

echo "================================================================"
echo "vLLM server (job ${SLURM_JOB_ID}, restart=${SLURM_RESTART_COUNT:-0})"
echo "  Node:    $(hostname)"
echo "  Model:   ${MODEL}"
echo "  TP:      ${TP}"
echo "  Port:    ${PORT}"
echo "  CTX:     ${MAX_MODEL_LEN}"
echo "  HF_HOME: ${HF_HOME}"
echo "  PixiEnv: ${PIXI_ENV}"
echo "  Extra:   ${EXTRA_VLLM_FLAGS}"
echo "================================================================"
echo "Connect from another node with:"
echo "    export VLLM_API_BASE=\"http://$(hostname):${PORT}/v1\""
echo "================================================================"
nvidia-smi -L | sed 's/^/  /'

trap 'echo "[$(date)] received SIGTERM — shutting down vLLM"; exit 0' TERM

pixi run --environment "${PIXI_ENV}" bash scripts/start_vllm_mgpus.sh \
    --model "${MODEL}" \
    --tp "${TP}" \
    --port "${PORT}" \
    --max-model-len "${MAX_MODEL_LEN}" \
    ${EXTRA_VLLM_FLAGS}
