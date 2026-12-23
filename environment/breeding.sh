# Source before invoking the breeding skill. Does not install or alter conda environments.
_traitpilot_breeding_root="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
source "$_traitpilot_breeding_root/skills/_shared/env.sh"
for _traitpilot_breeding_bin in "$(sk_env_bin "$SKILL_ENV_R")" "$(sk_env_bin "$SKILL_ENV_AGENT")" \
    "$_traitpilot_breeding_root/.skill-agent/breeding/bin"; do
    if [ -d "$_traitpilot_breeding_bin" ]; then
        export PATH="$_traitpilot_breeding_bin:$PATH"
    fi
done
if [ -d "$_traitpilot_breeding_root/.skill-agent/breeding/Rlib" ]; then
    export R_LIBS="$_traitpilot_breeding_root/.skill-agent/breeding/Rlib${R_LIBS:+:$R_LIBS}"
fi
unset _traitpilot_breeding_root _traitpilot_breeding_bin
