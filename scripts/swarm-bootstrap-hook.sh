#!/bin/bash

IFS= read -r -d '' payload || true

inv_present_re='([{,[[:space:]])"invocationNum"[[:space:]]*:'
inv_zero_re='([{,[[:space:]])"invocationNum"[[:space:]]*:[[:space:]]*0([[:space:]]*[,}])'
if [[ $payload =~ $inv_present_re ]]; then
    if [[ ! $payload =~ $inv_zero_re ]]; then
        printf '{}\n'
        exit 0
    fi
fi

ws_esc='([[:space:]]|\\[tnrf]|\\u(00(0[9a-dA-D]|1[c-fC-F]|20|85|[aA]0)|1680|200[0-9aA]|202[89fF]|205[fF]|3000|[fF][eE][fF][fF]))'
c_slash='(/|\\/|\\u002[fF])'
c_s='(s|\\u0073)'
c_w='(w|\\u0077)'
c_a='(a|\\u0061)'
c_r='(r|\\u0072)'
c_m='(m|\\u006[dD])'
cmd_end="(\"|${ws_esc})"
swarm_re="([{,[[:space:]])\"lastUserInput\"[[:space:]]*:[[:space:]]*\"${ws_esc}*${c_slash}${c_s}${c_w}${c_a}${c_r}${c_m}${cmd_end}"
if [[ ! $payload =~ $swarm_re ]]; then
    printf '{}\n'
    exit 0
fi

if ! command -v python3 >/dev/null 2>&1; then
    printf '{}\n'
    exit 0
fi

source_path=${BASH_SOURCE[0]}
case "$source_path" in
    /*) ;;
    *) source_path="$PWD/$source_path" ;;
esac
while [[ -L "$source_path" ]]; do
    link_target=$(readlink "$source_path") || {
        printf '{}\n'
        exit 0
    }
    case "$link_target" in
        /*) source_path=$link_target ;;
        *) source_path="${source_path%/*}/$link_target" ;;
    esac
done
SCRIPT_DIR=$(CDPATH= cd -P -- "${source_path%/*}" && pwd -P) || {
    printf '{}\n'
    exit 0
}

printf '%s' "$payload" | python3 -B "$SCRIPT_DIR/lib/swarm_bootstrap_hook.py"
