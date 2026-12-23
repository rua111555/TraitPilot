#!/usr/bin/env bash
# Source before starting TraitPilot. Preserve the currently active Python environment.
_traitpilot_dir="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
source "$_traitpilot_dir/skills/_shared/env.sh"
for _traitpilot_bin in "$HOME/.local/bin" "$(sk_env_bin "$SKILL_ENV_AGENT" || true)" "$_traitpilot_dir/.skill-agent/bin"; do
    if [ -d "$_traitpilot_bin" ]; then
        export PATH="$PATH:$_traitpilot_bin"
    fi
done
unset _traitpilot_bin _traitpilot_dir
for _traitpilot_cmd in plink gcta64; do
    command -v "$_traitpilot_cmd" || { echo "Missing $_traitpilot_cmd. See skills/gwas-pipeline/batch.md" >&2; return 1; }
done
unset _traitpilot_cmd
python -c "import numpy, pandas, scipy, matplotlib, httpx"
