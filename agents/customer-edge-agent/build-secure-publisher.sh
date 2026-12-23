#!/bin/sh
set -eu

output=${1:-/usr/libexec/customer-edge-agent/secure-libav-publisher}
cc=${CC:-cc}
source_dir=$(CDPATH= cd -- "$(dirname -- "$0")" && pwd)
mkdir -p "$(dirname "$output")"
"$cc" -O2 -fPIE -fstack-protector-strong -D_FORTIFY_SOURCE=2 \
  -Wl,-z,relro,-z,now -o "$output" "$source_dir/native-secure-publisher.c" \
  $(pkg-config --cflags --libs libavformat libavcodec libavutil)
chmod 0755 "$output"
