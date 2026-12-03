# TODO_NEXT — Step 06 (UIO + DMA buffers)

## State (2026-12-03)
The whole project stays on the **22.04 card**; the 24.04 runs are dropped.

**Stage A done, passed on the board** (22.04, kernel 5.15.0-1080, FW v1.05):
- `setup_udmabuf.sh`: u-dma-buf v5.9.0 built and loaded. udmabuf0/1/2 at phys
  0x36700000 / 0x36800000 / 0x36C00000 (all below 2 GB). CMA 1000 MB, ~985 MB free.
- `uio_dma_test.py` printed `Step 06 PASS` (11 cases, 0.07–0.11 ms each), before and after
  `uio_overlay.sh apply`.
- **Both runs used `/dev/uio4` ("fabric")**, a generic-uio node at 0xA0000000 that the board's
  base device tree already has. The overlay's `uio5` (step06-dma) is redundant on this card,
  and the `/dev/mem` fallback has never run. The dtc `reg_format` warnings are cosmetic:
  `uio5` has the right address and size.
- **Clock finding:** after the PYNQ load, `PL0_REF_CTRL=0x01010A00` (10 × 1) and
  `IOPLL_CTRL=0x15A00` (1500 MHz), so **pl_clk0 = 150 MHz**, not 100 MHz. PYNQ copies the
  `.hwh` divisors, which assume a 1000 MHz IOPLL. `clk_summary` still shows the firmware's
  100 MHz (15 × 1) because it caches the rate. Details and fix options: spec §4.
  This means step 05's board runs were overclocked (timing closed at 100 MHz, fmax ≈ 125).
  That goes into STATUS.md when step 06 closes.
- `pl_clock.py` now prints `IOPLL_CTRL` and a `VERDICT:` line. Copy the new version to the board.

`make bin_step06` has been run: `build/step05_linear_layer/linear_layer_accel.bit.bin`
(7,797,692 bytes, from the Aug 19 bitstream, which is current with the step 05 sources).

## Next — stage B on the 22.04 card (no PYNQ)
```bash
# dev VM: copy the .bit.bin and the updated pl_clock.py (board by IP, or from WSL)
scp build/step05_linear_layer/linear_layer_accel.bit.bin sw/step06_uio_dma/pl_clock.py <user>@<board-ip>:~/step06/

# board: REBOOT first, so PYNQ hasn't touched the PL or the clock
sudo xmutil listapps; sudo xmutil unloadapp       # if an app is active
cd ~/step06
sudo python3 pl_clock.py         # expect 15 x 1 -> 100 MHz, VERDICT: OK (firmware's own setting)
./setup_udmabuf.sh               # u-dma-buf doesn't survive a reboot
./load_bitstream.sh              # fpga_manager load; reports state and pl_clk0
sudo python3 pl_clock.py         # still 100 MHz?
sudo python3 uio_dma_test.py     # expect Step 06 PASS
```
If the first `pl_clock.py` doesn't say 100 MHz and running, stop: the clock fix
(spec §4) must be decided first.

## Open
- Whether `uio4` "fabric" is still there with no PYNQ load. If it is, `uio_overlay.sh`
  isn't needed on this card. Document it or drop it.
- Which PYNQ clock fix to adopt (BD IOPLL = 1500 MHz vs `Clocks.fclk0_mhz = 100` in the
  loader). Decide before step 07's first PYNQ load.
- Consider a test that forces the `/dev/mem` path, or drop that fallback.
