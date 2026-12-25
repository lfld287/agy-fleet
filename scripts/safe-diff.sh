#!/bin/bash

# Do not load the interpreter or wrapper helpers from relative PATH entries.
remaining=${PATH-}:
safe_path=
while [[ -n $remaining ]]; do
    entry=${remaining%%:*}
    remaining=${remaining#*:}
    [[ $entry == /* ]] && safe_path=${safe_path:+$safe_path:}$entry
done
export PATH=$safe_path
fail() {
    printf '[incomplete: %s]\n' "$1"
    exit 1
}
if [[ -z $PATH ]] || ! command -v python3 >/dev/null 2>&1; then
    fail 'python3 is required'
fi

source_path=${BASH_SOURCE[0]}
case "$source_path" in
    /*) ;;
    *) source_path="$PWD/$source_path" ;;
esac
while [[ -L "$source_path" ]]; do
    link_target=$(readlink "$source_path") || fail 'cannot resolve the wrapper path'
    case "$link_target" in
        /*) source_path=$link_target ;;
        *) source_path="${source_path%/*}/$link_target" ;;
    esac
done
SCRIPT_DIR=$(CDPATH= cd -P -- "${source_path%/*}" && pwd -P) || fail 'cannot resolve the wrapper directory'
exec python3 -B "$SCRIPT_DIR/lib/safe_diff.py" "$@"
