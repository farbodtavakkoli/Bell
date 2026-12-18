#!/usr/bin/env bash
set -euo pipefail

HERE="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"

if [ -d "$HERE/repo" ] && [ -d "$HERE/ml" ]; then
    SCALARLM_DIR="$HERE"
elif [ -d "$HERE/../repo" ] && [ -d "$HERE/../ml" ]; then
    SCALARLM_DIR="$(cd "$HERE/.." && pwd)"
else
    echo "ERROR: cannot locate the scalarlm folder (no repo/ and ml/ in $HERE or its parent)"
    exit 1
fi

REPO_DIR="$SCALARLM_DIR/repo"
ML_DIR="$SCALARLM_DIR/ml"

TARGET="${TARGET:-auto}"
if [ "$TARGET" = auto ]; then
    if [ -d /opt/rocm ] || command -v rocm-smi >/dev/null 2>&1; then TARGET=amd
    elif command -v nvidia-smi >/dev/null 2>&1; then TARGET=nvidia
    else echo "ERROR: cannot auto-detect GPU vendor; set TARGET=amd or TARGET=nvidia"; exit 1; fi
fi
VLLM_PIN_ARGS=()
case "$TARGET" in
    amd)
        BASE_NAME=amd;    ARCH_LIST=gfx942; VLLM_DEVICE=rocm
        DEFAULT_TAG=mi355-v1.8; DEFAULT_STAGE=cray:mi355-build
        TITLE="ScalarLM MI355X"
        DESCRIPTION="ScalarLM training+inference for AMD Instinct MI355X (gfx950/ROCm): NCCL/RCCL collectives, DDP+FSDP+FSDP2 verified on 8 GPUs, GRPO training mode"
        if [ "${AMD_VLLM_V032:-0}" != 1 ]; then
            VLLM_PIN_ARGS=(--build-arg VLLM_REPO=https://github.com/supermassive-intelligence/vllm-fork.git
                           --build-arg VLLM_BRANCH=main
                           --build-arg VLLM_COMMIT=281955fc63c823e8a439db82bf02ad9fffb199e2
                           --build-arg VLLM_FORK_PATCH=)
        fi ;;
    nvidia)
        BASE_NAME=nvidia; ARCH_LIST=9.0;    VLLM_DEVICE=cuda
        DEFAULT_TAG=h100-v1.9;  DEFAULT_STAGE=cray:h100-build
        TITLE="ScalarLM H100"
        DESCRIPTION="ScalarLM training+inference for NVIDIA H100 (sm_90/CUDA 12.9, torch 2.13): vLLM v0.32 with native Muse Glimmer, transformers 5.17+, NCCL collectives, DDP+FSDP+FSDP2, GRPO training mode, EFA multi-node (aws-ofi-nccl 1.22)" ;;
    trainium)
        BASE_NAME=trainium; ARCH_LIST=""; VLLM_DEVICE=neuron
        DEFAULT_TAG=trainium2-v1.0; DEFAULT_STAGE=cray:trainium2-build
        DOCKERFILE="$REPO_DIR/Dockerfile.trainium"
        : "${NEURON_BASE:?set NEURON_BASE to a Neuron vLLM serving image}"
        : "${NEURON_TRAIN_BASE:?set NEURON_TRAIN_BASE to a Neuron PyTorch training image}"
        TITLE="ScalarLM Trainium2"
        DESCRIPTION="ScalarLM training+inference for AWS Trainium2: Neuron vLLM serving, Neuron PyTorch LoRA training via Slurm, FSDP2 and HSDP" ;;
    *)  echo "ERROR: TARGET must be amd, nvidia or trainium (got '$TARGET')"; exit 1 ;;
esac

DOCKERFILE="${DOCKERFILE:-$REPO_DIR/Dockerfile}"
IMAGE_REPO="${IMAGE_REPO:-farbodatdocker/scalarlm}"
IMAGE_TAG="${IMAGE_TAG:-$DEFAULT_TAG}"
IMAGE="$IMAGE_REPO:$IMAGE_TAG"
BUILD_STAGE="${BUILD_STAGE:-$DEFAULT_STAGE}"
echo "==> Target: $TARGET  ->  $IMAGE"

[ -d "$REPO_DIR" ] || { echo "ERROR: $REPO_DIR not found (vendored server source)"; exit 1; }
[ -d "$ML_DIR" ]   || { echo "ERROR: $ML_DIR not found (the training recipe)"; exit 1; }

mkdir -p "$REPO_DIR/vllm"

echo "==> Staging ml/ into repo/ (single source of truth: $ML_DIR)"
want=$(find "$ML_DIR" -name '*.py' -not -path '*__pycache__*' | wc -l)
rm -rf "$REPO_DIR/ml"
rsync -a --inplace --no-times --no-perms --exclude='__pycache__' --exclude='*.pyc' \
    "$ML_DIR/" "$REPO_DIR/ml/" || true
got=$(find "$REPO_DIR/ml" -name '*.py' | wc -l)
echo "    $got python files staged"
if [ "$got" -ne "$want" ]; then
    echo "ERROR: staged $got of $want python files from $ML_DIR into $REPO_DIR/ml. Refusing to build." >&2
    exit 1
fi
if ! diff -rq -x '__pycache__' "$ML_DIR" "$REPO_DIR/ml" >/dev/null 2>&1; then
    echo "ERROR: $REPO_DIR/ml differs from $ML_DIR after staging. Refusing to build." >&2
    exit 1
fi

DIRTY=""
if [ -n "${REVISION:-}" ]; then
    DIRTY="-dirty"
    echo "    NOTE: REVISION supplied by caller; labelling revision as ${REVISION}${DIRTY}"
else
    REVISION="$(git -C "$SCALARLM_DIR" rev-parse HEAD 2>/dev/null || echo unknown)"
    if ! git -C "$SCALARLM_DIR" diff --quiet HEAD -- "$SCALARLM_DIR" 2>/dev/null; then
        DIRTY="-dirty"
        echo "    WARNING: working tree has uncommitted changes; labelling revision as ${REVISION}${DIRTY}"
    fi
fi

echo "==> Building $BUILD_STAGE from $REPO_DIR"
docker build --network=host --platform linux/amd64 \
    --build-arg BASE_NAME="$BASE_NAME" \
    --build-arg TORCH_CUDA_ARCH_LIST="$ARCH_LIST" \
    --build-arg VLLM_TARGET_DEVICE="$VLLM_DEVICE" \
    ${NEURON_BASE:+--build-arg NEURON_BASE="$NEURON_BASE"} \
    ${NEURON_TRAIN_BASE:+--build-arg NEURON_TRAIN_BASE="$NEURON_TRAIN_BASE"} \
    ${VLLM_PIN_ARGS[@]+"${VLLM_PIN_ARGS[@]}"} \
    ${EXTRA_BUILD_ARGS:-} \
    -f "$DOCKERFILE" \
    -t "$BUILD_STAGE" \
    "$REPO_DIR"

echo "==> Adding entrypoint + provenance labels (metadata only, no layers rebuilt)"
BUILDDIR="$(mktemp -d)"
trap 'rm -rf "$BUILDDIR"' EXIT
MAINTAINER_NAME="${MAINTAINER_NAME:-Farbod Tavakkoli}"
MAINTAINER_EMAIL="${MAINTAINER_EMAIL:-farbodtavakoli@gmail.com}"

cat > "$BUILDDIR/Dockerfile" <<EOF
FROM $BUILD_STAGE
CMD ["/app/cray/scripts/start_one_server.sh"]
LABEL org.opencontainers.image.title="${TITLE}"
LABEL org.opencontainers.image.description="${DESCRIPTION}"
LABEL org.opencontainers.image.revision="${REVISION}${DIRTY}"
LABEL org.opencontainers.image.authors="${MAINTAINER_NAME} <${MAINTAINER_EMAIL}>"
LABEL maintainer="${MAINTAINER_NAME} <${MAINTAINER_EMAIL}>"
LABEL org.opencontainers.image.source="https://github.com/farbodtavakkoli/OTel"
LABEL org.opencontainers.image.licenses="Apache-2.0"
LABEL org.opencontainers.image.version="${IMAGE_TAG}"
EOF
docker build -t "$IMAGE" "$BUILDDIR"

echo
echo "==> Built $IMAGE"
echo "    revision: $(docker inspect "$IMAGE" --format '{{index .Config.Labels "org.opencontainers.image.revision"}}')"
echo "    size:     $(docker images --format '{{.Size}}' "$IMAGE" | head -1)"
echo
RUNBOOK=DOCKER_IMAGE_MI355.md; [ "$TARGET" = nvidia ] && RUNBOOK=DOCKER_IMAGE_H100.md; [ "$TARGET" = trainium ] && RUNBOOK=DOCKER_IMAGE_TRAINIUM2.md
echo "Next: run the acceptance gates in $RUNBOOK before publishing."
echo "At minimum, one FSDP and one DDP run whose final loss matches the fingerprints there."
