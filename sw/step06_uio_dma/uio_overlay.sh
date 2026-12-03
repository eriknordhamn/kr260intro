#!/usr/bin/env bash
# Apply / remove / show the step 06 UIO device-tree overlay via configfs.
# Usage: ./uio_overlay.sh apply | remove | status
set -euo pipefail
OV=/sys/kernel/config/device-tree/overlays/step06_uio
here=$(cd "$(dirname "$0")" && pwd)

status() {
  if [ -d "$OV" ]; then echo "overlay: $(cat $OV/status)"; else echo "overlay: not applied"; fi
  for d in /sys/class/uio/uio*; do
    [ -e "$d" ] || { echo "no UIO devices"; return; }
    echo "$(basename $d): name=$(cat $d/name) map0=$(cat $d/maps/map0/addr) size=$(cat $d/maps/map0/size)"
  done
}

case "${1:-status}" in
  apply)
    [ -f "$here/dma_uio.dtbo" ] || dtc -@ -I dts -O dtb -o "$here/dma_uio.dtbo" "$here/dma_uio.dtso"
    if [ -d "$OV" ]; then echo "already applied"; else
      sudo mkdir "$OV"
      sudo sh -c "cat '$here/dma_uio.dtbo' > '$OV/dtbo'"
      echo "applied"
    fi
    status ;;
  remove)
    if [ -d "$OV" ]; then sudo rmdir "$OV" && echo "removed"; else echo "not applied, nothing removed"; fi
    status ;;
  status) status ;;
  *) echo "usage: $0 apply|remove|status"; exit 1 ;;
esac
