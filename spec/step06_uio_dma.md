# Step 06 — UIO + DMA buffers (driver spec)

No new RTL: this step reuses step 05's bitstream (`linear_layer_accel.bit`) unchanged and
replaces the PYNQ driver with one built on the kernel interfaces PYNQ wraps. The spec is
therefore a *driver* spec: the contract the PS side must meet, and why it is shaped this way.

## 1. Goal and non-goals
**Goal:** run step 05's eleven test cases, bit-identical inputs and results, with no PYNQ in
the process that drives the hardware. This makes the stack independent of Kria-PYNQ, which
supports Ubuntu 22.04 only (`install.sh` refuses anything else; Ubuntu 22.04 standard support
ends 2027-04). The driver doesn't depend on 22.04, but it has only been run there: the project
stays on the 22.04 card until step 08 (decided 2026-12-03), so the 24.04 run is deferred.

**Non-goals:** new RTL; interrupts (polling only); scatter-gather; cached buffers with explicit
sync (§6); performance beyond reporting the per-call time; a reusable library.

## 2. What replaces what
| PYNQ | Step 06 | Why it's needed |
|---|---|---|
| `Overlay()` loads `.bit`, sets PL clocks from `.hwh` | Stage A: PYNQ still loads it (`load_overlay_pynq.py`). Stage B: `fpga_manager` (`load_bitstream.sh`) | §4 |
| PYNQ's base overlay `pynq.dtbo` (`afi0`) sets the PS port widths | `ps_port_width.py`, run by `load_bitstream.sh` | §4 |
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
  - PYNQ's base overlay (`/usr/local/share/pynq-venv/pynq-dts/pynq.dtbo`, inserted by
    `insert_dtbo.py`) already carries such a node, `fabric@A0000000`, wired to PL interrupt
    GIC SPI 0x59. When that overlay is present the driver uses it, and `uio_overlay.sh` adds a
    second, unused node at the same address. Without it (PYNQ's overlay removed, or a card
    with no PYNQ), `dma_uio.dtso` is what provides the UIO device. It stays.
  - `dtc` warns about `reg` cells when compiling `dma_uio.dtso`, because it can't see the
    target's `#address-cells`/`#size-cells`. The applied node has the right address and size.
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
  - **PS master port width.** `M_AXI_HPM0_FPD` is 128-bit in the block design, but its
    PS-side width is a PS register (FPD_SLCR `AFI_FS` bits [9:8]: 0/1/2 = 32/64/128) that
    the bitstream can't set. Boot firmware v1.05 leaves it at 32 (`AFI_FS=0x0`). What sets
    it to 128 on a PYNQ card is PYNQ's base overlay: `pynq.dtbo` has an `afi0` node
    (`xlnx,afi-fpga`, `config-afi`), and applying it programs the port widths. That overlay
    is inserted after boot by `insert_dtbo.py`, so whether `AFI_FS` is already right when
    `load_bitstream.sh` runs depends on timing. One boot read `0x0`, another `0x200`.
    A plain `fpga_manager` load doesn't touch it. At 32 bits, an
    AXI-Lite write reaches only registers in the first 32-bit lane of each 128-bit word.
    The DMA's `DMACR` (0x00, 0x30) works, so reset and run look fine, but SA/DA/LENGTH are
    lost, and the first transfer times out with `DMASR=0`: no error bits, nothing halted.
    `load_bitstream.sh` runs `ps_port_width.py`, which sets bits [9:8] = 2 if needed and
    reports the old and new values, or that nothing was written. `uio_dma_test.py` refuses to run unless HPM0 is 128-bit. HPC0, the
    DMA's memory port (AFIFM `RDCTRL`/`WRCTRL` = `0x3B0`), is already 128-bit from the
    firmware and is only reported. Note the two registers encode width in opposite
    directions: `AFI_FS` 0 = 32-bit, AFIFM 0 = 128-bit. Found and verified 2026-12-03,
    stage B, with PYNQ's overlay removed (`rmdir .../overlays/pynq`) and `AFI_FS` forced
    back to `0x0`.
    - Rejected: a 32-bit `M_AXI_HPM0` in the BD. That would remove the dependency, but it
      changes step 05's bitstream, which step 06 deliberately reuses unchanged.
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
  Measured: 0.07–0.10 ms per layer, the same at 150 MHz (stage A) and 100 MHz (stage B), so
  still software-bound, but 5–7× less than through PYNQ.
- Runs done 2026-12-03, all on the 22.04 card, all `Step 06 PASS`:
  | Load | PS port width | Registers via |
  |---|---|---|
  | PYNQ (stage A), pl_clk0 150 MHz | set by `pynq.dtbo` | UIO `fabric` (PYNQ's) |
  | `fpga_manager` (stage B), 100 MHz | `AFI_FS` written by hand | UIO `fabric` (PYNQ's) |
  | `fpga_manager`, 100 MHz | already set by `pynq.dtbo` | UIO `fabric` (PYNQ's) |
  | `fpga_manager`, 100 MHz, PYNQ overlay removed | set by `ps_port_width.py` | `/dev/mem` |
  | same | same | UIO `step06-dma` (`dma_uio.dtso`) |

  The width check was seen refusing at `AFI_FS=0x0`. The 24.04 run is deferred (§1).

## 8. Known limits
- Polling, no interrupts. A UIO interrupt (`interrupts` in the overlay, `read()` on
  `/dev/uioN`) is the next refinement.
- Buffers are fixed at module load.
- PYNQ loads put pl_clk0 at 150 MHz on firmware v1.05; stage B relies on the firmware's 100 MHz (§4).
- Stage B depends on `ps_port_width.py` setting HPM0 to 128-bit after every boot (§4).
- On a PYNQ card, PYNQ's base overlay is inserted after boot and can land before or after
  `load_bitstream.sh`. Both orders are handled (the UIO lookup is by address, and the width is
  set if needed), but what is in place before the load varies from boot to boot.
