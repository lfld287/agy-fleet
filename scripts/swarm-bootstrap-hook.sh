#!/bin/bash

IFS= read -r -d '' payload || true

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

# Only use the invocation shortcut for a simple top-level object. Tokenize
# strings (including escapes) and flat arrays; defer nested objects and
# escaped key names to Python, where only the actual top-level key counts.
json_ws='[[:space:]]*'
json_string='"([^"\\]|\\.)*"'
json_number='-?(0|[1-9][0-9]*)(\.[0-9]+)?([eE][+-]?[0-9]+)?'
json_scalar="(${json_string}|${json_number}|true|false|null)"
json_array="\[${json_ws}(${json_scalar}(${json_ws},${json_ws}${json_scalar})*${json_ws})?\]"
json_member='"[^"\\]*"'"${json_ws}:${json_ws}(${json_scalar}|${json_array})${json_ws}"
flat_object_re="^${json_ws}\{${json_ws}(${json_member}(,${json_ws}${json_member})*)?\}${json_ws}$"
inv_present_re='([{,][[:space:]]*)"invocationNum"[[:space:]]*:'
inv_zero_re='([{,][[:space:]]*)"invocationNum"[[:space:]]*:[[:space:]]*-?0([[:space:]]*[,}])'
if [[ $payload =~ $inv_present_re && ! $payload =~ $inv_zero_re && $payload =~ $flat_object_re ]]; then
    printf '{}\n'
    exit 0
fi

# Do not load the interpreter or wrapper helpers from relative PATH entries.
remaining=${PATH-}:
safe_path=
while [[ -n $remaining ]]; do
    entry=${remaining%%:*}
    remaining=${remaining#*:}
    [[ $entry == /* ]] && safe_path=${safe_path:+$safe_path:}$entry
done
export PATH=$safe_path
if [[ -z $PATH ]] || ! command -v python3 >/dev/null 2>&1; then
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
