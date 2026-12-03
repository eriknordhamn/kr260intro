#!/usr/bin/env bash
# Step 06, stage B: load the bitstream with the kernel's fpga_manager, no PYNQ.
# Needs linear_layer_accel.bit.bin (make bin_step06 on the dev machine).
# Reports every step, including the PL clock afterwards (fpga_manager does
# not set it; PYNQ did) and the PS master port width, which fpga_manager
# also leaves alone (boot firmware: 32-bit; this design: 128-bit).
set -euo pipefail
BIN=linear_layer_accel.bit.bin
MGR=/sys/class/fpga_manager/fpga0
here=$(cd "$(dirname "$0")" && pwd)

[ -f "$here/$BIN" ] || { echo "$BIN missing: run make bin_step06 and copy it here"; exit 1; }
echo "fpga_manager before: $(cat $MGR/state)"
echo "active xmutil app (unload it first if one is listed as active):"
sudo xmutil listapps 2>/dev/null | grep -i -e active -e "^ *[0-9]" || echo "  (xmutil not available)"

sudo cp "$here/$BIN" /lib/firmware/
echo 0 | sudo tee $MGR/flags >/dev/null        # 0 = full bitstream
echo "$BIN" | sudo tee $MGR/firmware >/dev/null
echo "fpga_manager after: $(cat $MGR/state)"
sudo python3 "$here/ps_port_width.py"
sudo python3 "$here/pl_clock.py"
