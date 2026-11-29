# TODO_NEXT — Step 06 (UIO + DMA buffers)

## State
Written 2026-11-29, **nothing run yet** (no board access when written).
- `sw/step06_uio_dma/`: `uio_dma_test.py` (driver + step 05's test cases), `load_overlay_pynq.py`
  (stage A loader), `setup_udmabuf.sh`, `dma_uio.dtso` + `uio_overlay.sh`, `load_bitstream.sh` +
  `pl_clock.py` (stage B), `run_pynq.sh` (copy).
- `make bin_step06` (bootgen → `.bit.bin`), never run.
- Contract: `spec/step06_uio_dma.md`.
- Board: boot FW v1.05 (kriasetup). The step 05 bitstream is already on the board in `~/step05/`.

## Next commands — 22.04 card, stage A
```bash
# on the board
mkdir -p ~/step06 && cd ~/step06
cp ~/step05/linear_layer_accel.bit ~/step05/linear_layer_accel.hwh .
# copy sw/step06_uio_dma/* here (scp from the dev machine or git pull)
sudo apt install -y device-tree-compiler          # if not already
./setup_udmabuf.sh                                 # builds + loads u-dma-buf, prints phys addrs
./run_pynq.sh load_overlay_pynq.py                 # PYNQ loads the bitstream, then exits
sudo python3 uio_dma_test.py                       # /dev/mem path (no overlay yet)
./uio_overlay.sh apply                             # UIO node for 0xA0000000
sudo python3 uio_dma_test.py                       # UIO path; expect "Registers: UIO /dev/uioN"
sudo python3 pl_clock.py                           # record what PYNQ set (reference for stage B)
```
Expect `Step 06 PASS` both times. Record: u-dma-buf version and phys addresses, UIO device,
per-case times vs step 05.

## Then — stage B (no PYNQ at all)
```bash
make bin_step06            # dev machine; copy build/step05_linear_layer/linear_layer_accel.bit.bin to ~/step06
# board: reboot first so PYNQ hasn't touched the PL or clock
sudo xmutil unloadapp      # if an app is active
./setup_udmabuf.sh && ./uio_overlay.sh apply
./load_bitstream.sh        # reports fpga_manager state and pl_clk0
sudo python3 uio_dma_test.py
```
If `pl_clock.py` doesn't show ~100 MHz running, stop: decide the clock fix (spec §4) before
going on.

## Then — 24.04 card
Same stage B sequence. `setup_udmabuf.sh` builds against kernel 6.8; numpy from apt
(`sudo apt install python3-numpy`).

## Unknowns to settle on the board
- Does `uio_pdrv_genirq` bind the overlay node as expected (dtc warnings about `reg` cells are
  expected from the overlay; check `uio_overlay.sh status`)?
- Does stage B's DMA reset complete (it times out if the PL clock isn't running)?
- Are u-dma-buf's buffers below 2 GB on both cards?
