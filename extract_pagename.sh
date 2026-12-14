#!/bin/sh

#perl -pe 's/^.*?:Page /Page /' "$@" | egrep '^Page [0-9.@]+ .*:' |perl -pe 's/^Page [0-9.@]+ (.*?): .*$/$1/'|uniq
#egrep '^Page [0-9.@]+ .*:' "$@" |perl -pe 's/^Page [0-9.@]+ (.*?): .*$/$1/'|LC_ALL=C sort | LC_ALL=C uniq
egrep '^Page [0-9.@]+ .*:' "$@" |perl -pe 's/^Page [0-9.@]+ (.*?): .*$/$1/'|uv run src/wingerbot/uniquify.py
