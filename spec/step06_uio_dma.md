# Step 06 — UIO + DMA buffers (driver spec)

No new RTL: this step reuses step 05's bitstream (`linear_layer_accel.bit`) unchanged and
replaces the PYNQ driver with one built on the kernel interfaces PYNQ wraps. The spec is
therefore a *driver* spec: the contract the PS side must meet, and why it is shaped this way.

## 1. Goal and non-goals
**Goal:** run step 05's eleven test cases, bit-identical inputs and results, with no PYNQ in
the process that drives the hardware. This makes the stack independent of Kria-PYNQ, which
supports Ubuntu 22.04 only (`install.sh` refuses anything else; Ubuntu 22.04 standard support
ends 2027-04). The same driver is meant to run on the Ubuntu 24.04 card.

**Non-goals:** new RTL; interrupts (polling only); scatter-gather; cached buffers with explicit
sync (§6); performance beyond reporting the per-call time; a reusable library.

## 2. What replaces what
| PYNQ | Step 06 | Why it's needed |
|---|---|---|
| `Overlay()` loads `.bit`, sets PL clocks from `.hwh` | Stage A: PYNQ still loads it (`load_overlay_pynq.py`). Stage B: `fpga_manager` (`load_bitstream.sh`) | §4 |
| `ol.axi_dma_0` register access (`MMIO`) | UIO node from a device-tree overlay (`dma_uio.dtso`), `mmap` of `/dev/uioN`; `/dev/mem` fallback | §3 |
| `allocate()` (XRT/`zocl` BO from CMA) | `u-dma-buf` module: `/dev/udmabufN` + `phys_addr` in sysfs | §5 |
| `transfer()` / `wait()` | AXI DMA simple-mode registers (PG021) | §3 |
| `flush()` / `invalidate()` | Uncached mapping (`O_SYNC`) | §6 |
| `XILINX_XRT`, venv, `run_pynq.sh` | System `python3` + numpy, run as root | — |

## 3. Register access and DMA protocol
- DMA register window: `0xA0000000`, 64 KB (`linear_layer_accel_bd.tcl`, `assign_bd_address`).
  If the block design's address changes, change `DMA_BASE` and `dma_uio.dtso` with it.
- UIO: `generic-uio` node at that address. The Kria kernel command line already has
  `uio_pdrv_genirq.of_id=generic-uio`. The driver finds the UIO device whose `map0` address
  matches, rather than trusting `uioN` numbering.
- Every register access is one aligned 32-bit load/store (numpy `uint32` view of the mmap).
  Slicing the `mmap` object copies bytes and may issue narrower accesses.
- Sequence per layer (same as step 05, spec/step05_linear_layer.md §3):
  1. Once: `MM2S_DMACR.Reset`, wait until it clears (resets both channels); set `RS` on both.
  2. Arm S2MM first: `S2MM_DA`, `S2MM_DA_MSB`, then `S2MM_LENGTH = 4*M` (writing LENGTH
     starts the channel).
  3. MM2S vector: `MM2S_SA`/`MSB`, `MM2S_LENGTH = 2*N_padded`; poll `MM2S_DMASR.Idle`.
  4. MM2S weights: same, `LENGTH = 2*M*N_padded`; poll.
  5. Poll `S2MM_DMASR.Idle`. Clear `IOC` (write 1). Read back `S2MM_LENGTH`: in simple mode
     it holds the bytes actually written up to `TLAST`. PYNQ hides this; the driver reports
     a mismatch.
- Any of `DMASR[6:4]` (internal / slave / decode error) aborts with the register value. A 1 s
  timeout aborts with the register value (bitstream not loaded, or PL clock not running).
- The 26-bit length register (`c_sg_length_width`) caps one transfer at 64 MB - 1; the largest
  test packet is 16 KB.

## 4. Bitstream loading
- **Stage A (22.04 card):** `./run_pynq.sh load_overlay_pynq.py`, then the PYNQ process exits.
  The configured PL and the PL clock setting outlive it. Isolates "UIO + buffers" from
  "loading".
- **Stage B (no PYNQ):** `make bin_step06` on the dev machine (`bootgen -process_bitstream bin`
  → `linear_layer_accel.bit.bin`), then `load_bitstream.sh`: copy to `/lib/firmware`, flags 0
  (full), write the name to `/sys/class/fpga_manager/fpga0/firmware`.
  - **PL clock.** `fpga_manager` doesn't set `pl_clk0`. PYNQ does, but wrongly on this board:
    it writes the `.hwh`'s divisors (10 × 1, computed for a 1000 MHz IOPLL) straight into
    `PL0_REF_CTRL` without reading the real IOPLL. Boot firmware v1.05 runs IOPLL at 1500 MHz
    (`IOPLL_CTRL=0x15A00`: FBDIV 90, DIV2), so after a PYNQ load pl_clk0 is **150 MHz**
    (measured 2026-12-03, stage A). Step 05 closed timing at 100 MHz with WNS +2.0 ns
    (fmax ≈ 125 MHz), so every PYNQ-loaded run so far was overclocked and passed on margin
    that isn't guaranteed. The firmware's own setting is 15 × 1 = 100 MHz, so stage B is
    expected to be correct *because* nothing touches the clock — `pl_clock.py` confirms it
    after a reboot. The kernel's `clk_summary` caches the boot-time rate and doesn't see
    PYNQ's write; read the register (`pl_clock.py`), not `clk_summary`.
    - Fix for any PYNQ load (steps 01–05, and 07+ if they keep PYNQ): either set the BD's
      Zynq PS IOPLL to match the firmware (1500 MHz) so the `.hwh` carries 15 × 1, or set
      `pynq.Clocks.fclk0_mhz = 100` after `Overlay()`, which derives divisors from the real
      PLL. Not decided; it belongs to whichever step next builds or loads through PYNQ.
  - An `xmutil` app (`k26-starter-kits`) may own the PL at boot; unload it first.
  - Production-style alternative, not used here: `xmutil loadapp` with an app directory
    (`.bit.bin` + `.dtbo` + `shell.json`) whose overlay carries both the fpga-region and the
    UIO node.

## 5. DMA buffers (u-dma-buf)
- Three regions created by module parameters: `udmabuf0` 1 MB (vector), `udmabuf1` 4 MB
  (weights), `udmabuf2` 1 MB (results). Largest test packets: 8 KB, 16 KB, 24 bytes.
- Physically contiguous, from CMA. The physical address comes from
  `/sys/class/u-dma-buf/<name>/phys_addr`; userspace has no other way to get one.
- **Reach:** the DMA's masters see only `HPC0_DDR_LOW` (0 – 2 GB). The driver refuses a buffer
  that ends above `0x80000000`. CMA sits in low memory on this board, but nothing else
  guarantees it.
- Size changes are module parameters (`setup_udmabuf.sh`); the driver reads sizes from sysfs.
- Rejected: `/dev/dma_heap` (no physical address to userspace); `pyxrt` buffers (needs XRT
  and `zocl`, i.e. the same glue Kria-PYNQ installs); `/dev/mem` on a `mem=`-reserved region
  (works, but no allocator and boot-argument changes).

## 6. Cache coherency
`O_SYNC` makes u-dma-buf map the region uncached, so CPU writes reach DDR before MM2S reads
them and S2MM results are never hidden by stale cache lines. Cost: slow CPU access to the
buffers, irrelevant at these sizes. Alternative for later: cached mapping plus explicit
`sync_for_device` / `sync_for_cpu` through u-dma-buf's sysfs, which is what PYNQ's
`flush()` / `invalidate()` correspond to.

## 7. Verification
- Same seed (`20260819`), same cases and order as step 05 → identical operands. Same Python-int
  reference with 32-bit truncation. Prints `PASS <case>` lines and `Step 06 PASS`.
- Per-call time is printed; compare with step 05's ~0.55 ms per call (spec/step05 §8). Most of
  step 05's overhead was Python-side PYNQ calls, so a drop is expected but not a goal.
- Order of runs: stage A on 22.04 (with and without the UIO overlay, i.e. both register
  paths), stage B on 22.04, then stage B on the 24.04 card.

## 8. Known limits
- Polling, no interrupts. A UIO interrupt (`interrupts` in the overlay, `read()` on
  `/dev/uioN`) is the next refinement.
- Buffers are fixed at module load.
- PYNQ loads put pl_clk0 at 150 MHz on firmware v1.05; stage B relies on the firmware's 100 MHz (§4).
