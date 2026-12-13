#!/bin/sh
# Use Lightroom's Lua generation on hosted Macs without a global install.
set -eu
: "${RUNNER_TEMP:?}" "${GITHUB_PATH:?}"
work="$(mktemp -d "$RUNNER_TEMP/rollprep-lua.XXXXXX")"
cd "$work"
curl --fail --silent --show-error --retry 3 --max-time 60 \
  https://www.lua.org/ftp/lua-5.1.5.tar.gz -o lua-5.1.5.tar.gz
printf '%s\n' '2640fc56a795f29d28ef15e13c34a47e223960b0240e8cb0a82d9b0738695333  lua-5.1.5.tar.gz' | shasum -a 256 -c -
tar -xzf lua-5.1.5.tar.gz
make -C lua-5.1.5/src -j 3 MYCFLAGS=-DLUA_USE_POSIX lua
mkdir bin
cp lua-5.1.5/src/lua bin/lua5.1
bin/lua5.1 -v
printf '%s\n' "$work/bin" >> "$GITHUB_PATH"
