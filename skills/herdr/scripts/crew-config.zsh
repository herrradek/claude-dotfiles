# crew-config.zsh — owner settings of the herdr crew, sourced by crew.sh and crew-args.sh.
#
# Reads ${CREW_CONFIG:-$HOME/.config/herdr-crew/crew.env}: one KEY=value per line, '#' comments and blank
# lines ignored, one pair of surrounding quotes stripped. Nothing is evaluated: no $VAR, ~ or $(...)
# expansion, so a value is used exactly as written. Only the keys in CREW_CONFIG_KEYS are accepted.
# An environment variable of the same name overrides the file. A required key missing in both fails fast.
# Template with every key explained: config/crew.env.example.

CREW_CONFIG_KEYS=(
  CREW_BASE_URL CREW_API_KEY_FILE CREW_MODEL CREW_CTX_WINDOW
  CREW_WORK CREW_MAIN_REPO CREW_REPO_GLOB
  CREW_CC_CMD CREW_CC_MENU CREW_CC_CHOICE CREW_CS_CHOICE CREW_CS_MODEL CREW_CS_CMD
  CREW_GUARDRAIL_RE CREW_CX_MODEL CREW_CX_VERSION CREW_CX_EFFORT CREW_CTX_LIMIT
)
# only what the OpenCode crew cannot run without; everything else has a neutral default or is optional
CREW_CONFIG_REQUIRED=(CREW_BASE_URL CREW_API_KEY_FILE CREW_MODEL)

# crew_config_load <file>: sets every allowed key as a global shell variable (not exported)
crew_config_load() {
  local f="$1" line key val n=0
  local -A from_env
  for key in $CREW_CONFIG_KEYS; do (( ${+parameters[$key]} )) && from_env[$key]=1; done
  if [[ -e "$f" ]]; then
    [[ -f "$f" && -r "$f" ]] || { print -u2 -- "crew: config not readable: $f"; return 1; }
    while IFS= read -r line || [[ -n "$line" ]]; do
      n=$((n + 1))
      [[ "$line" =~ '^[[:space:]]*(#.*)?$' ]] && continue
      if [[ ! "$line" =~ '^(CREW_[A-Z0-9_]+)=(.*)$' ]]; then
        print -u2 -- "crew: $f:$n: expected KEY=value"; return 1
      fi
      key=$match[1]; val=$match[2]
      if (( ! ${CREW_CONFIG_KEYS[(Ie)$key]} )); then
        print -u2 -- "crew: $f:$n: unknown key $key (allowed: $CREW_CONFIG_KEYS)"; return 1
      fi
      [[ ${#val} -ge 2 && ( "$val" == \"*\" || "$val" == \'*\' ) ]] && val=${val[2,-2]}
      (( ${+from_env[$key]} )) || typeset -g "$key=$val"
    done < "$f"
  fi
  local -a missing
  for key in $CREW_CONFIG_REQUIRED; do [[ -n "${(P)key:-}" ]] || missing+=($key); done
  if (( $#missing )); then
    print -u2 -- "crew: missing required config: ${missing[*]} (set them in $f, template config/crew.env.example, or in the environment)"
    return 1
  fi
  [[ -n "${CREW_CTX_WINDOW:-}" ]] || typeset -g CREW_CTX_WINDOW=128000
  [[ "$CREW_CTX_WINDOW" == <1-> ]] || { print -u2 -- "crew: CREW_CTX_WINDOW must be a positive integer: $CREW_CTX_WINDOW"; return 1; }
  return 0
}
