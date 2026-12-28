#!/bin/sh
# Builds the measuring instruments into .cache/. They only read: no budget or result is changed.
#   tests/setup.sh          the two HarfBuzz meters, needed by experiments 7, 15, 16 and 18
#   tests/setup.sh qemu     also the QEMU plugin, needed by experiments 12 and 14
# CACHE=somewhere tests/setup.sh builds elsewhere.
set -eu
cd "$(dirname "$0")/.."
cache=${CACHE:-.cache}
mkdir -p "$cache/hb-browser" "$cache/boot" "$cache/src"

fetch() {   # url sha256 file
    [ -f "$3" ] || curl -fsSL -o "$3.part" "$1" && { [ -f "$3" ] || mv "$3.part" "$3"; }
    echo "$2  $3" | sha256sum -c --quiet
}

# The revision that Chrome 159.0.8154.112 and Firefox 162.0.1 ship.
rev=316e8022228475d7cf35c2b08f6acd5ebf93da57
fetch "https://github.com/harfbuzz/harfbuzz/archive/$rev.tar.gz" \
    5d7d1297ddad3932d0f7b65a7b561b93a3187be079b139f4dede9e64fb56bb25 "$cache/src/harfbuzz-browser.tar.gz"
tar -xzf "$cache/src/harfbuzz-browser.tar.gz" -C "$cache/src"
src=$cache/src/harfbuzz-$rev/src
c++ -std=c++17 -O2 -fno-exceptions -fno-rtti -I"$src" tests/cost.cc "$src/harfbuzz.cc" -o "$cache/hb-browser/cost" -lpthread

# The release that the experiments use as a library.
fetch https://github.com/harfbuzz/harfbuzz/releases/download/15.2.0/harfbuzz-15.2.0.tar.xz \
    e2ec49090744383cdbe7df808c1cedaafba06a97be8dc4211fe546ba585f12cb "$cache/src/harfbuzz-15.2.0.tar.xz"
tar -xJf "$cache/src/harfbuzz-15.2.0.tar.xz" -C "$cache/src"
c++ -std=c++17 -O2 -fno-exceptions -fno-rtti -I"$cache/src/harfbuzz-15.2.0/src" tests/observe.cc -o "$cache/observe" -lpthread

# Makes the step by step comparisons of experiments 16 and 18 faster.
cc -O3 -shared -fPIC tests/ids.c -o "$cache/ids.so"

if [ "${1:-}" = qemu ]; then
    cc -O2 -shared -fPIC $(pkg-config --cflags glib-2.0) tests/bootcount.c -o "$cache/boot/bootcount.so"
fi
echo "built in $cache"
