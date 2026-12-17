#!/bin/sh
set -eu

root=$(git rev-parse --show-toplevel)
cd "$root"

case "${1:-}" in
    --index) [ "$#" -eq 1 ] ;;
    --history)
        [ "$#" -eq 2 ]
        revision=$(git rev-parse --verify --end-of-options "$2^{commit}")
        if [ "$(git rev-parse --is-shallow-repository)" != false ]; then
            printf '%s\n' 'The public history check requires a full checkout.' >&2
            exit 1
        fi
        ;;
    *) printf '%s\n' "Usage: $0 --index | --history <commit>" >&2; exit 2 ;;
esac

set -- "$@" ':(top,icase).planning' ':(top,icase).local' ':(top,icase).gsd'
mode=$1
shift
if [ "$mode" = --index ]; then
    blocked=$(git ls-files -- "$@")
else
    shift
    blocked=$(git log --full-history -1 --format=%H "$revision" -- "$@")
fi

# A home directory path names its owner. History mode reads every commit's
# patch and message, because a path removed later is still published. The two
# hosted-runner homes name nobody.
home='/(Users|home)/[A-Za-z0-9._-]+'
if [ "$mode" = --index ]; then
    status=0
    text=$(git grep --cached -hI -e '') || status=$?
    [ "$status" -le 1 ] || exit "$status"
else
    text=$(git log --root --diff-merges=separate --text --patch --format=%B "$revision" --)
fi
named=$(printf '%s\n' "$text" | LC_ALL=C grep -aoE "$home" |
    LC_ALL=C grep -vxE '/home/(runner|linuxbrew)' || true)
if [ -n "$named" ]; then
    printf '%s\n' 'Public Git contains a home directory path.' >&2
    exit 1
fi

# Words only this maintainer can know are private, such as titles they own.
# The list is ignored by Git, so CI and other contributors skip this.
if [ -f .local/private-terms ]; then
    terms=$(grep -v '^[[:space:]]*$' .local/private-terms || true)
    if [ -n "$terms" ] &&
       printf '%s\n' "$text" | grep -aiF -e "$terms" >/dev/null; then
        printf '%s\n' 'Public Git contains a word from .local/private-terms.' >&2
        exit 1
    fi
fi

if [ -n "$blocked" ]; then
    printf '%s\n' 'Public Git contains a reserved private path (.planning, .local or .gsd).' >&2
    exit 1
fi
