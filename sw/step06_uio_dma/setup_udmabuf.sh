#!/usr/bin/env bash
# Build and load u-dma-buf (github.com/ikwzm/udmabuf) for step 06.
# Creates /dev/udmabuf0..2 (vector, weights, results). Reports every step.
# Usage: ./setup_udmabuf.sh          (build if needed, then load)
#        ./setup_udmabuf.sh unload
set -euo pipefail
SRC=${UDMABUF_SRC:-$HOME/udmabuf}
SIZES="udmabuf0=1048576 udmabuf1=4194304 udmabuf2=1048576"

if [ "${1:-}" = unload ]; then
  sudo rmmod u-dma-buf && echo "unloaded u-dma-buf" || echo "u-dma-buf was not loaded"
  exit 0
fi

if lsmod | grep -q '^u_dma_buf'; then
  echo "u-dma-buf already loaded:"; ls /dev/udmabuf* ; exit 0
fi

if [ ! -f "$SRC/u-dma-buf.ko" ]; then
  echo "== building u-dma-buf in $SRC for kernel $(uname -r)"
  sudo apt-get install -y build-essential "linux-headers-$(uname -r)" git
  [ -d "$SRC" ] || git clone https://github.com/ikwzm/udmabuf "$SRC"
  ( cd "$SRC" && echo "source version: $(git describe --tags --always)" && make )
else
  echo "== using existing $SRC/u-dma-buf.ko ($(cd "$SRC" && git describe --tags --always))"
fi

echo "== insmod u-dma-buf $SIZES"
sudo insmod "$SRC/u-dma-buf.ko" $SIZES
for n in 0 1 2; do
  d=/sys/class/u-dma-buf/udmabuf$n
  echo "udmabuf$n: phys $(cat $d/phys_addr) size $(cat $d/size)"
done
grep -i cma /proc/meminfo
