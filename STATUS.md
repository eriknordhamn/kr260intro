# Project Status

> **Renumbered 2026-11-29:** a new step 06 (UIO + DMA buffers) was inserted.
> Activation + chaining is now step 07 and ML inference step 08; references in
> earlier sections were updated to the new numbers.

## Current Step: 07 — Activation + Chaining — NOT STARTED

ReLU (or similar) in the PL, and layer-to-layer data flow that stays in the
fabric instead of returning to the PS between layers. Step 05's timings make
the case for it: every invocation costs ~0.55 ms of fixed host overhead
regardless of size, so chaining is worth more than any kernel speedup.
Step 06 cut that to ~0.08 ms without PYNQ, and it is still overhead.

Before its first PYNQ load, step 07 must fix the PL clock: PYNQ sets 150 MHz
on this board's firmware (see step 06 below, and `spec/step06_uio_dma.md` §4).

## Step 06 — UIO + DMA buffers — COMPLETE

Step 05's bitstream, unchanged, driven without PYNQ: UIO register access,
`u-dma-buf` buffers, the AXI DMA's registers by hand, and bitstream loading
through `fpga_manager`. Verified on the KR260 (22.04 card) through every path
the driver has: `uio_dma_test.py` printed `Step 06 PASS`, the same eleven
cases as step 05, at 0.07–0.10 ms per layer against step 05's ~0.55 ms. It
turned up two things PYNQ had been doing silently, one of them wrongly: the
PL clock (150 MHz instead of 100) and the PS master port width. Contract:
`spec/step06_uio_dma.md`; the walkthrough below covers what happened.

## Step 05 — Linear Layer — COMPLETE

Matrix-vector multiply, 8 int16 lanes per 128-bit beat = 8 MACs/cycle. Two
input packets (vector, then weight rows) with the vector cached in BRAM and
N learned from the first packet's beat count, so the IP still needs no
AXI4-Lite interface. Built, deployed and verified on the KR260:
`linear_layer_test.py` printed `Step 05 PASS` across eleven cases. The
design contract is `spec/step05_linear_layer.md`; the walkthrough below
covers what happened building it.

**Correction found in step 06:** those board runs were at **150 MHz**, not
the 100 MHz the design was timed for (WNS +2.0 ns, fmax ≈ 125 MHz). PYNQ
copies the `.hwh` clock divisors, which assume a 1000 MHz IOPLL; boot
firmware v1.05 runs the IOPLL at 1500 MHz. They passed on margin that isn't
guaranteed. Step 06 has since run the same bitstream at the correct 100 MHz.

## Step 04 — Dot Product Kernel — COMPLETE

First real compute in the PL. A streaming dot-product kernel sits where step
03 looped the DMA's `M_AXIS_MM2S` straight back into its `S_AXIS_S2MM`. Both
operand vectors arrive interleaved on the single stream (`a0 b0 a1 b1 …`,
`TLAST` on the final beat), so the vector length is implicit in the packet
and the IP needs no control interface at all — no AXI4-Lite, no registers.
Built to a bitstream, deployed, and verified on the KR260:
`dot_product_test.py` printed `Step 04 PASS`. The design contract is
`spec/step04_dot_product.md`, backfilled on 2026-08-20; the walkthrough below
covers what happened building it.

## Step 03 — DMA Loopback — COMPLETE

AXI DMA wired in a block design with its MM2S (read) stream looped
directly back into its S2MM (write) stream — no PL logic in between.
Built to a bitstream, deployed, and verified on the KR260.
`dma_loopback_test.py` DMA'd a 1024-word buffer PS→PL→PS and confirmed
every word matched, printing `Step 03 PASS`. See the walkthrough below.

## Step 02 — AXI-Lite Echo Register — COMPLETE

RTL simulated, packaged as a Vivado IP core, wired to the Zynq PS in a
block design, built to a bitstream, deployed, and verified on the KR260.
`echo_test.py` wrote and read back five test values (including
`0x00000000` and `0xFFFFFFFF`) through the AXI-Lite register and printed
`Step 02 PASS`. See the walkthrough below for how the pipeline fits
together, or `docs/vivado-flow.html` for the diagrammed version.

## Step 01 — Environment / Hello Overlay — COMPLETE

Bitstream built, PYNQ installed via the Kria-PYNQ installer, overlay
deployed and loaded on the board. `load_overlay.py` printed `Step 01 PASS`.

### Notes

- `build.tcl` had a bug where the `.hwh` glob path used `.srcs/` instead of
  `.gen/` — fixed. Future `make step01` runs will complete without a manual
  copy step.
- The full build takes ~20 min on an i5-8500 (synthesis dominates).
- Deploy/load required two `sudo` env fixes not obvious from the plain
  instructions — see the "Issue Log: overlay load on the board" section
  below and `docs/board-setup.md` for the working command.

---

## Issue Log: PYNQ install on the KR260

Getting PYNQ working on the board took several rounds of troubleshooting.
Recorded here so we don't re-derive this from scratch on a future board
re-image.

**Root cause of all of it:** the KR260 runs *stock Canonical Ubuntu*, not
Xilinx's all-in-one custom PYNQ board image. A plain `pip install pynq`
assumes the latter — it expects headers, libraries, and a CMA allocator
that Xilinx normally pre-bundles. On stock Ubuntu, none of that exists yet,
so pip's source build fails repeatedly, one missing piece at a time:

1. **Read timeout mid-download.** `pynq` ships only as a ~60MB source
   tarball (no prebuilt ARM64 wheel). A slow/flaky board connection hit
   pip's default socket read timeout partway through. Not fixed directly —
   superseded by switching to the Kria-PYNQ installer (see below), which
   handles retries as part of its own flow.

2. **`fatal error: xf86drm.h: No such file or directory`.** Missing
   `libdrm-dev` — needed to build PYNQ's DisplayPort extension. (The KR260
   does have a DisplayPort output, so this dependency is genuinely used,
   not dead weight.)

3. **`fatal error: libxlnk_cma.h: No such file or directory`.** Missing the
   legacy `xlnk` CMA allocator header/library. This one isn't available via
   `apt` at all — it's something Xilinx builds and bundles themselves as
   part of their board image tooling, not a package in Ubuntu's repos.
   This is what confirmed raw `pip install pynq` wasn't the right approach
   on stock Ubuntu — chasing missing native headers one apt package at a
   time wasn't converging.

### Plan change: use the Kria-PYNQ installer, not raw pip

Switched to AMD/Xilinx's dedicated installer, built for exactly this
situation (PYNQ on stock Ubuntu for Kria SOMs):

```bash
git clone https://github.com/Xilinx/Kria-PYNQ.git
cd Kria-PYNQ
sudo bash install.sh -b KR260
```

This installs system dependencies, builds the native CMA/display pieces,
and — importantly — **installs PYNQ into a dedicated virtual environment**
at `/usr/local/share/pynq-venv`, rather than system or user Python. It also
stands up JupyterLab as a systemd service (`:9090/lab`, password `xilinx`),
which this project doesn't use but is available.

**Consequence for how we run scripts on the board:** every script that
touches PYNQ must use that venv's interpreter explicitly —
`/usr/local/share/pynq-venv/bin/python3` — not plain `python3` or
`sudo python3` (which resolves to system Python and won't find PYNQ).
`docs/board-setup.md` and `sw/step01_hello`'s deploy instructions are
updated to reflect this.

Confirmed working: `import pynq` succeeds and reports a version when
run through the venv interpreter.

---

## Issue Log: overlay load on the board

Even with PYNQ installed and the bitstream copied over, `load_overlay.py`
failed twice more under plain `sudo /usr/local/share/pynq-venv/bin/python3`,
both times because `sudo` doesn't inherit the calling shell's environment
the way the plain instructions assumed.

1. **`Device.devices` was empty** — `pynq.Device` warned
   `No devices found, is the XRT environment sourced?`, even though
   `sudo xbutil examine` (outside Python) showed the device as ready.

2. **`FileNotFoundError: .../t.xclbin`** — once the device was found,
   `Overlay()` failed building the temporary xclbin. PYNQ shells out to
   `xclbinutil`, and there are two copies on this board: the Ubuntu `xrt`
   apt package's (`/usr/bin/xclbinutil`), which **segfaults** on this
   board, and a working one bundled in the pynq-venv.

Chasing each with a hand-plumbed `sudo VAR=... PATH=...` line worked but
felt like guesswork, so before settling for it we looked for where the
board's own tooling solves the same problem — `jupyter.service` also runs
as root via systemd and also needs PYNQ working, so however it gets a
correct environment must be the vendor-intended mechanism, not something
to reverse-engineer ourselves.

Found it: `/usr/local/bin/start_jupyter.sh` (systemd's `ExecStart`) begins
with a comment — *"Source the environment as the init system won't"* — and
explicitly re-sources `/etc/environment` and every `/etc/profile.d/*.sh`.
`/etc/profile.d/pynq_venv.sh` is where `XILINX_XRT=/usr` actually comes
from, plus it activates the PYNQ venv (which is what puts the working
`xclbinutil` first on `PATH` in a normal login shell) and runs a
device-tree-overlay insert step. None of that runs under a plain `sudo`
because `sudo`, like systemd, doesn't inherit login-shell environment.

**Resolution:** rather than pass `XILINX_XRT`/`PATH` by hand, mirror what
`start_jupyter.sh` does — re-source `/etc/environment` +
`/etc/profile.d/*.sh` as root, then launch the venv's Python. Wrapped as
`sw/run_pynq.sh`; any script that touches PYNQ on the board should run
through it:

```bash
./run_pynq.sh load_overlay.py
```

Output: `Overlay loaded successfully.` / `IP cores in overlay:
['zynq_ultra_ps_e_0']` / `Step 01 PASS`.

---

## Issue Log: `insert_dtbo.py` traceback after an Ubuntu upgrade

2026-08-19, between steps 04 and 05. After `sudo apt update && sudo apt
upgrade` and a reboot, every login printed a traceback from
`/usr/local/share/pynq-venv/pynq-dts/insert_dtbo.py` — the device-tree
overlay insert that `/etc/profile.d/pynq_venv.sh` runs on *every login
shell*, not something our own scripts invoke.

The upgrade did include a new kernel, which made this look serious: two
things PYNQ depends on are kernel-bound. The configfs overlay interface
`insert_dtbo.py` writes into is a Xilinx downstream patch that a generic
Ubuntu kernel lacks, and `zocl` is XRT's kernel module. Either going missing
would break bitstream loading outright.

Neither had. What the board actually showed:

```
uname -r                              -> 5.15.0-1077-xilinx-zynqmp   (right flavour)
ls /sys/kernel/config/device-tree/    -> overlays                    (interface present)
lsmod | grep zocl                     -> zocl 204800 0               (loaded)
ls .../device-tree/overlays/          -> k26-starter-kits_image_1  pynq
dmesg | grep -i overlay               -> only "memory leak will occur if
                                         overlay removed" warnings, which are
                                         what the kernel always says when an
                                         overlay adds properties
bash -lc true                         -> clean, no traceback
```

`dkms` not being installed is also normal here — `zocl` ships prebuilt with
the Kria kernel package rather than being built from source, so there is
nothing for DKMS to rebuild.

**Conclusion: a one-time failure on the first login after reboot, most
likely `insert_dtbo.py` racing the starter-kit firmware overlay or the FPGA
manager while they were still settling.** A later login inserted the overlay
successfully (dmesg timestamps it at t=41s) and every login since has been
clean. Step 05's full hardware test passed on this kernel afterwards.

Recorded as unconfirmed rather than solved: the original traceback text was
not captured, and without its exception line the race is inference, not
proof. If it recurs, grab that line first. The standing recommendation —
now in `docs/board-setup.md` — is to `apt-mark hold` the kernel packages,
since surviving this particular bump was luck rather than design.

**Recurred 2026-12-03, exception line captured:** `PermissionError: [Errno
13] Permission denied: '/sys/kernel/config/device-tree/overlays/pynq/dtbo'`,
from `pynq/devicetree.py` line 101, on the first login after a reboot. So it
is not a crash in the insert itself: the login shell runs `insert_dtbo.py`
as the normal user, and writing the configfs `dtbo` needs root. The `pynq`
overlay was nonetheless present afterwards, so something running as root
inserted it. Most likely the `jupyter` service, which sources the same
profile script; that's inferred, not checked. The traceback is harmless,
but the overlay matters more than it looked: it carries the `fabric` UIO
node and the `afi0` node that sets the PS port widths. Step 06 depends on
neither (see its walkthrough), but it explains why the PS state at a given
moment after boot varies.

---

## Completed Steps

- **Step 01 — Environment / Hello Overlay.** Vivado build → PYNQ install via
  Kria-PYNQ installer → bitstream deployed and loaded on the board,
  `Step 01 PASS`. See issue logs above for the PYNQ-install and
  overlay-load gotchas hit along the way.

- **Step 02 — AXI-Lite Echo Register.** First custom RTL, packaged as a
  Vivado IP core and wired to the Zynq PS. Verified on hardware —
  `echo_test.py` printed `Step 02 PASS` after five write/read-back checks.
  See the walkthrough below.

- **Step 03 — DMA Loopback.** Stock Xilinx AXI DMA IP only, no custom
  RTL — validates the bulk-transfer path ahead of step 04's compute
  kernel. Verified on hardware — `dma_loopback_test.py` DMA'd a
  1024-word buffer PS→PL→PS and printed `Step 03 PASS`. See the
  walkthrough below.

- **Step 04 — Dot Product Kernel.** First compute in the PL: a streaming
  dot-product kernel between the DMA's MM2S and S2MM channels, operands
  interleaved on one stream, length implicit in `TLAST`. Verified on
  hardware — `dot_product_test.py` printed `Step 04 PASS`. See the
  walkthrough below.

- **Step 05 — Linear Layer.** Matrix-vector multiply at 8 MACs/cycle over a
  128-bit stream, vector cached in BRAM, dimensions implicit in the packet
  structure. Verified on hardware — `linear_layer_test.py` printed
  `Step 05 PASS`. Two Xilinx/PYNQ defaults cost the most time here and are
  now in `docs/`: the DMA's 14-bit buffer-length register, and PYNQ's
  `ip_dict` serving a stale parameter value. See the walkthrough below and
  `spec/step05_linear_layer.md`. Ran at 150 MHz rather than 100 on the
  board; found in step 06.

- **Step 06 — UIO + DMA buffers.** No new RTL: step 05's bitstream driven
  with no PYNQ: UIO or `/dev/mem` registers, `u-dma-buf` buffers, DMA
  registers by hand, `fpga_manager` loading. Verified on hardware —
  `uio_dma_test.py` printed `Step 06 PASS` on every register and loading
  path. Found PYNQ's wrong PL clock and the PS port width it sets silently.
  See the walkthrough below and `spec/step06_uio_dma.md`.

---

## Step 02 walkthrough: AXI-Lite Echo Register

Goal: prove the PS↔PL *control* path (register read/write over
AXI4-Lite) before attempting bulk data movement (step 03, DMA). The
whole pipeline, file by file:

```
rtl/step02_axi_lite_echo/axi_lite_echo.sv     hand-written RTL
sim/step02_axi_lite_echo/                     xsim testbench, no Vivado project needed
vivado/step02_axi_lite_echo/package_ip.tcl    RTL -> Vivado IP core (headless)
vivado/step02_axi_lite_echo/axi_lite_echo_overlay_bd.tcl   PS + IP block design (from GUI export)
vivado/step02_axi_lite_echo/build.tcl         ties it together -> .bit + .hwh
sw/step02_axi_lite_echo/                      PYNQ driver (board-side)
```

### RTL — `rtl/step02_axi_lite_echo/axi_lite_echo.sv`

A minimal AXI4-Lite slave: one 32-bit register at address 0x0, write
then read back. Deliberately the simplest legal AXI4-Lite slave —
unpipelined (one write or read in flight at a time), single register so
address bits aren't decoded. Port names follow Xilinx's standard
`S_AXI_*` naming convention on purpose: Vivado's IP packager and block
design tooling auto-infer the AXI4-Lite interface, clock, and reset
purely from those names, which is what makes `package_ip.tcl` below
fully scriptable instead of requiring manual interface wiring in the
GUI.

### Simulation — `sim/step02_axi_lite_echo/`

`tb_axi_lite_echo.sv` drives the DUT directly (no Vivado project, no
board) with self-checking write/read-back transactions — reset value,
two distinct values, and a back-to-back write/read to catch handshake
bugs. `run_sim.sh` (→ `make sim_step02`) compiles and runs it under
`xsim` in batch mode. This is the fast inner loop for RTL changes —
seconds, not the ~20 minutes a full bitstream rebuild takes.

### `vivado/step02_axi_lite_echo/package_ip.tcl`

Turns the RTL into a Vivado IP core Vivado's block-design canvas can
place. Fully headless — no GUI needed to *run* it (a one-off GUI
session was used earlier only to confirm Vivado's interface
auto-detection worked as expected; those exact commands, journaled by
Vivado, were cleaned up into this script). Steps:

1. Creates a throwaway project (`build/step02_axi_lite_echo/_vivado_project`)
   containing only `axi_lite_echo.sv`, added by reference (not copied).
2. `ipx::package_project` — packages it as IP, auto-inferring the
   `S_AXI` AXI4-Lite (`aximm`), clock, and reset bus interfaces from the
   signal names.
3. Re-opens the packaged core (`ipx::edit_ip_in_project`) to set
   vendor/description/revision metadata.
4. Regenerates GUI/checksum files and saves (`ipx::create_xgui_files`,
   `ipx::update_checksums`, `ipx::save_core`).
5. Closes both scratch projects it opened.

Output: `build/step02_axi_lite_echo/ip_repo/component.xml` (gitignored,
regenerated on demand — `make package_step02`).

### `vivado/step02_axi_lite_echo/axi_lite_echo_overlay_bd.tcl`

Not hand-written — this is Vivado's own **File → Export Block Design as
TCL** output, committed close to verbatim, per CLAUDE.md's
GUI-once-then-export convention. Recreates the block design:

- Zynq UltraScale+ PS, board preset applied, with `M_AXI_HPM0_FPD`
  (labelled `M_AXI_GP0` in the underlying Tcl properties — Xilinx's GUI
  and property-name conventions disagree here) enabled and GP1/GP2
  disabled — the one AXI-Lite master port we need, nothing else.
- An instance of the packaged `axi_lite_echo` IP.
- An AXI SmartConnect between them (auto-inserted by Connection
  Automation during the interactive session), plus a
  `proc_sys_reset` block generating the synchronized reset the
  SmartConnect and echo IP need.
- Address map: `axi_lite_echo`'s register is mapped at `0xA0000000`
  (4 KB address window — AXI's minimum decode granularity, even though
  the register itself is 4 bytes).

The GUI session that produced this only happens again if the block
design itself changes (new IP, new connections) — routine RTL edits
inside `axi_lite_echo.sv` don't touch this file at all.

### `vivado/step02_axi_lite_echo/build.tcl`

The end-to-end headless build, structured like step01's but sourcing
the exported block-design script instead of inlining `create_bd_cell`
calls directly:

1. Creates the project, registers `ip_repo/` as an IP repository
   (`set_property ip_repo_paths`) so `axi_lite_echo` resolves in the
   catalog.
2. Sources `axi_lite_echo_overlay_bd.tcl` — builds, validates, and
   saves the block design.
3. `make_wrapper` generates the HDL top-level wrapping the block
   design, added to the project as the synthesis top.
4. Runs synthesis, then implementation through bitstream generation,
   checking `PROGRESS` after each and erroring out on failure rather
   than silently continuing.
5. Copies the `.bit` and `.hwh` deliverables out to
   `build/step02_axi_lite_echo/`.

Requires `package_ip.tcl` to have already run (`make step02` chains
`package_step02` before `build.tcl` automatically).

### Makefile targets

| Target | Does |
|---|------|
| `make sim_step02` | RTL testbench under `xsim` — seconds |
| `make package_step02` | RTL → Vivado IP core (headless) |
| `make step02` | Full bitstream build (packages IP first, then `build.tcl`) — ~20 min |

### Software (planned)

`sw/step02_axi_lite_echo/` — a PYNQ driver script (run via
`./run_pynq.sh`, per the established board-side convention) that loads
the overlay, writes a value to the echo register through PYNQ's
register/MMIO access, reads it back, and asserts it matches.

---

## Step 03 walkthrough: DMA Loopback

Goal: prove the PS↔PL *bulk-transfer* path (AXI DMA moving a buffer
PS→PL→PS) before attempting a compute kernel that actually processes
the stream (step 04). No custom RTL — the DMA's `M_AXIS_MM2S` output is
wired straight into its own `S_AXIS_S2MM` input, so a buffer read out
of DDR streams directly back into a second DDR buffer with no PL logic
between them. File by file:

```
vivado/step03_dma_loopback/create_bd_scratch_project.tcl   scratch project for GUI block-design work
vivado/step03_dma_loopback/dma_loopback_bd.tcl              PS + AXI DMA block design (from GUI export)
vivado/step03_dma_loopback/build.tcl                        ties it together -> .bit + .hwh
sw/step03_dma_loopback/                                     PYNQ driver (board-side)
```

Unlike step 02, there's no `package_ip.tcl` — both IP blocks (Zynq PS,
AXI DMA) are stock Xilinx IP, nothing to package.

### Block design

Built interactively in the GUI (Direct Register mode — Scatter Gather
disabled, both MM2S and S2MM channels enabled), then exported via
**File → Export Block Design as TCL**. Two gotchas hit along the way,
now recorded in `docs/xilinx-tools.md`'s block-design gotchas section
so they don't cost time again:

1. **Validation failed with unconnected clocks** the first pass — some
   of the DMA's clock inputs weren't picked up because Connection
   Automation was run in separate passes for `S_AXI_LITE` and `M_AXI`
   rather than all at once. Fixed by re-running Connection Automation
   until it stopped offering anything new.
2. **`M_AXI_MM2S`/`M_AXI_S2MM` were never offered for auto-wiring at
   all**, and validation didn't flag it as an error. Root cause: the
   PS's `S_AXI_HP0_FPD` slave port — needed for any PL master to reach
   DDR at DMA-relevant bandwidth — is **off by default**, unlike
   `M_AXI_HPM0_FPD` which the board preset enables automatically.
   Connection Automation has no compatible slave to route to when it's
   disabled, so it silently offers nothing instead of erroring. Fixed
   by re-customizing the Zynq PS block (PS-PL Configuration → PS-PL
   Interfaces → Slave Interface → AXI HP), then re-running Connection
   Automation, which then wired both ports through.

   Note the port that actually ended up enabled was **`S_AXI_HPC0_FPD`**,
   the cache-coherent one — the exported TCL sets `PSU__USE__S_AXI_GP0` and
   its address segments read `SAXIGP0/HPC0_DDR_LOW`, not HP0. Both live on
   the same "AXI HP" page of the dialog, which is why the distinction is
   easy to lose; see `docs/xilinx-tools.md`.

### `vivado/step03_dma_loopback/build.tcl`

Same shape as step 02's `build.tcl` minus the IP-packaging
prerequisite: create project → source the exported block-design script
→ `make_wrapper` → synthesis → implementation/bitstream → copy `.bit`/
`.hwh` out to `build/step03_dma_loopback/`. Clean build: 0 errors, 0
critical warnings, synthesis ~46s / implementation ~4 min on this
design.

### `sw/step03_dma_loopback/dma_loopback_test.py`

Allocates two `pynq.allocate()` buffers (physically-contiguous,
cache-coherent — a regular numpy array isn't safe to hand to a DMA
engine), fills the send buffer with a 1024-word test pattern, arms
`dma.recvchannel.transfer()` before `dma.sendchannel.transfer()` (so
`S_AXIS_S2MM`'s `tready` is already asserted when MM2S starts pushing
data into the loopback wire), waits on both channels, then compares
buffers word-for-word.

**Verified on hardware:**
```
$ ./run_pynq.sh dma_loopback_test.py
Overlay loaded successfully.
IP cores in overlay: ['axi_dma_0', 'zynq_ultra_ps_e_0']
All 1024 words matched.
Step 03 PASS
```

### Makefile targets

| Target | Does |
|---|------|
| `make step03` | Full bitstream build (no IP packaging step needed) |

---

## Step 04 walkthrough: Dot Product Kernel

Goal: put real arithmetic in the stream path step 03 proved out. The DMA
loopback wire is cut and the kernel dropped in between, so a buffer read out
of DDR is *processed* on its way back rather than merely copied.

```
rtl/step04_dot_product/dot_product.sv              the kernel
sim/step04_dot_product/tb_dot_product.sv           self-checking testbench (10 checks)
vivado/step04_dot_product/package_ip.tcl           packages the kernel as an IP core
vivado/step04_dot_product/dot_product_accel_bd.tcl PS + AXI DMA + kernel block design
vivado/step04_dot_product/build.tcl                ties it together -> .bit + .hwh
sw/step04_dot_product/dot_product_test.py          PYNQ driver (board-side)
```

### Interface: no control interface

Both operand vectors arrive interleaved on the single MM2S stream:

```
beat:  0   1   2   3        2N-2   2N-1
data:  a0  b0  a1  b1  ...  a[N-1] b[N-1](TLAST)
                 |
                 v
out:   sum(TLAST)     one beat, S2MM writes 4 bytes back to DDR
```

Vector length is implicit in `TLAST`, so the IP has **no registers and no
AXI4-Lite port at all** — the entire block design is step 03's with the
loopback wire cut. Chosen over a second DMA channel or AXI-Lite-loaded
weights precisely because it reuses step 03's design almost verbatim; the
pairing convention is the artificial part, and step 05 revisits it when a
matrix needs real operand bandwidth.

### RTL — `rtl/step04_dot_product/dot_product.sv`

Even beats latch an `a`, odd beats supply the matching `b`, multiply signed,
and accumulate into a 64-bit register. `TLAST` emits the accumulator's low 32
bits as one output beat (also marked `TLAST`, which is what tells S2MM the
transfer is done) and clears the accumulator, so back-to-back packets are
independent. Two deliberate choices worth remembering:

- `s_axis_tready = !m_axis_tvalid` — the input stalls only while a result is
  waiting to be drained, and is **not** a function of `m_axis_tready`. That
  keeps a combinational path from running downstream `TREADY` into upstream
  `TREADY`. Costs one cycle at end-of-packet, nothing in steady state.
- A malformed packet (`TLAST` on an even beat, so the last `a` has no `b`)
  discards the dangling element and emits the accumulator anyway. Flushing
  beats hanging: a stalled kernel would wedge the DMA channel with no error
  visible to the PS.

Step 04 predates the project's SystemVerilog convention and is Verilog-2001
throughout (`reg`/`wire`, bare `always @(posedge …)`).

### Simulation — `sim/step04_dot_product/`

Ten self-checking cases under xsim, all passing: signed operands, `TVALID`
gaps, randomized backpressure, back-to-back packets, 1024 pairs, and the
malformed odd-beat packet.

### Block design — the export that never landed

`dot_product_accel_bd.tcl` is **a hand-edited copy of step 03's export, not
a GUI export**. The GUI session's *File → Export Block Design as TCL* never
wrote the file — it stayed at its pre-session mtime and unchanged in git —
and `build.tcl` sources the committed script, so the bitstream was built from
the hand-edit.

That was caught and checked rather than assumed. Comparing the scratch
project's `dot_product_accel.bd` against the committed TCL:

- same 6 cells: `zynq_ultra_ps_e_0`, `axi_dma_0`, `dot_product_0`, `axi_smc`,
  `axi_smc_1`, `rst_ps8_0_99M`
- all 8 interface nets identical, including `M_AXIS_MM2S → s_axis`,
  `m_axis → S_AXIS_S2MM`, and `axi_smc_1/M00_AXI → S_AXI_HPC0_FPD`
- `c_include_sg = 0` in both

The committed script is therefore trustworthy and the design reproducible
from source. **Decision: left alone** — re-exporting would overwrite a
known-good, now hardware-validated file with a functionally identical one.
The general lesson (confirm with `git status` that an export actually landed)
is now a rule in `CLAUDE.md` and a checklist item in
`docs/vivado-gui-session.md`.

Synthesis emits one warning worth recognising rather than chasing:
`[Synth 8-7071] port 'm_axis_mm2s_tkeep' … is unconnected` — the kernel has
no `TKEEP` input, so the DMA's output has nowhere to go. Benign for a stream
where every beat carries all four bytes. Written up in
`docs/xilinx-tools.md`.

### `sw/step04_dot_product/dot_product_test.py`

Same buffer discipline as step 03 (`pynq.allocate()`, receive channel armed
before the send channel), with the operands interleaved into one send buffer
via `send_buf[0::2] = a` / `send_buf[1::2] = b`. Test design worth keeping:

- operands drawn from ±2**15 so a 1024-element sum comfortably exceeds
  2**32 — that is what actually exercises the output truncation, instead of
  passing on small numbers
- the reference sum is computed with Python ints, not numpy: 1024 products of
  ~2**30 risk overflowing int64 accumulation, and a silently wrapped
  reference would "confirm" a wrapped result
- negative operands throughout — an unsigned multiply passes an all-positive
  test perfectly
- three back-to-back packets with no reload, proving the accumulator really
  clears on `TLAST`

Before the board run, the driver was verified off-board by stubbing PYNQ with
a model of the RTL's semantics and running the real script against it. That
validated the interleaving, the truncation masking, and the numpy/PYNQ API
usage — and nothing about DMA arming, cache coherency on HPC0, or whether
`TLAST` actually arrives. Those only the board can answer, and it did.

**Verified on hardware:** `./run_pynq.sh dot_product_test.py` — all five
lengths (n = 1, 2, 8, 64, 1024) and all three back-to-back packets matched,
ending in `Step 04 PASS`.

### Makefile targets

| Target | Does |
|---|------|
| `make sim_step04` | Standalone xsim testbench run |
| `make package_step04` | Packages the kernel into `build/step04_dot_product/ip_repo/` |
| `make bd_step04` | Scratch project for GUI block-design work |
| `make validate_step04` | Sources + validates the block design only (~1 min) |
| `make step04` | Full bitstream build |

### Deferred deliberately

Simulating the whole block design with the **Zynq UltraScale+ VIP**
(`set_property SELECTED_SIM_MODEL tlm [get_bd_cells /zynq_ultra_ps_e_0]`)
would run the full PS→DMA→kernel→DMA→PS round trip in xsim, catching wiring
and DMA-behaviour bugs the unit testbench cannot. It sees nothing above the
AXI layer, though — PYNQ buffers, cache coherency, and channel arming order
stay invisible — and it costs a project-based `launch_simulation` flow rather
than the standalone `xvlog`/`xelab` one. Step 04 passed on the first board
run, so it was never needed. Build it on a *second* unexplained board
failure, not the first.

---

## Step 05 walkthrough: Linear Layer

Goal: the arithmetic core of a dense NN layer, y = W·x, and the first step to
go faster than one MAC per cycle.

The **contract — protocol, numeric semantics, driver obligations, resource
budget — lives in `spec/step05_linear_layer.md`**, which was written
alongside the RTL. This section is what happened building it and is not a
restatement of that document.

```
rtl/step05_linear_layer/linear_layer.sv          the kernel
sim/step05_linear_layer/tb_linear_layer.sv       self-checking TB (11 cases)
spec/step05_linear_layer.md                      the design spec
vivado/step05_linear_layer/                      package_ip / scratch project / build
sw/step05_linear_layer/linear_layer_test.py      PYNQ driver (board-side)
```

### The decision that shaped everything: the stream is the bottleneck

int16 was chosen over floating point after establishing that the ZU5EV has
no hardened FP — the DSP48E2 is a fixed-point block, and an FP MAC would be
assembled from DSPs plus fabric, with an accumulator loop whose multi-cycle
adder latency forces interleaved partial sums and costs bit-exact
verification against a Python reference.

More importantly, at 128 bits per beat and ~100 MHz the DMA delivers exactly
8 int16 operands per cycle, so a single 8-lane MAC array consumes the entire
stream. Widening the array further would idle. That is why step 05 is 8
lanes and not 16 or 32, and why the next throughput lever is a wider stream
or a faster clock rather than more multipliers.

### Verification: the testbench was made to fail on purpose

Eleven self-checking cases passed on the first run, which is not by itself
evidence of anything. Three deliberate mutations of the RTL established that
the testbench has teeth:

| Mutation | Result |
|---|---|
| Drop `$signed` on one lane operand | Killed — 12 checks fail |
| Remove the accumulator reset at row end | Killed — 11 checks fail |
| Declare `prod2` unsigned | **Survived** |

The survivor is worth understanding rather than patching around. Zero- vs
sign-extending a negative product perturbs the 48-bit accumulator by exactly
2**32, and the output beat is `acc[31:0]` — so the error lands entirely in
bits the protocol already discards, and no black-box test can see it. The
declaration was left correct anyway: it becomes load-bearing the moment a
result is requantized with a right shift, which is what step 07/08 needs.

### Implementation

Clean build: 8 DSP48E2 of 1248 exactly as predicted, 3.5 BRAM tiles for the
whole design, WNS **+2.013 ns** at 100 MHz, zero critical warnings. The
~8 ns critical path means this closes at roughly 125 MHz with no RTL change
and no further — the spec's throughput note was corrected to say so.

### The GUI export silently didn't land — again

`File → Export Block Design as TCL` wrote
`build/step05_linear_layer/_vivado_project/linear_layer.tcl` — the project
directory, named after the block design — while the repo path stayed empty.
Identical to step 04, and only caught because `git status` is now a
mandatory post-GUI check.

`docs/vivado-gui-session.md` now prescribes the Tcl Console instead:

```tcl
write_bd_tcl -force /abs/path/to/vivado/<step>/<design_name>_bd.tcl
```

Same call, explicit destination, and it errors visibly rather than writing
somewhere else. The first export also captured Scatter Gather still enabled
and an unused `M_AXI_HPM1_FPD`; both were fixed in a second GUI pass rather
than hand-patched, so the committed script is a genuine export. Vivado
cannot rename a block design, so the BD kept the name `linear_layer` and the
exported script's `set design_name` line — which Vivado itself labels
`# CHANGE DESIGN NAME HERE` — was edited to `linear_layer_accel` and
validated headlessly.

### Two defaults that cost the most time

Both are now in `docs/`, because neither is step-specific.

**1. The AXI DMA's buffer length register defaults to 14 bits.** A
16383-byte cap on any single transfer. Step 05 hit it at exactly 16384 bytes
(a 4096×2 layer). It is a *hard* cap for this protocol, not an
inconvenience: `TLAST` delimits the weight packet and each `transfer()` call
emits its own, so splitting a layer across two transfers would end a row
early and desynchronise every row after it. Raised to 26 bits (64 MB) —
one line in the BD script, validated, rebuilt.

**2. PYNQ's `ip_dict` served a stale value.** After the rebuild the `.hwh`
on the board read 26 in both its uppercase and lowercase `PARAMETER` blocks,
and PYNQ *still* enforced 16383. The driver's diagnostic settled it:

```
DMA ceiling: hwh=26 ip_dict=14 -> using 26 bits (67108863 bytes)
             limits before (16383, 16383, 16383)
             limits after  (67108863, 67108863, 67108863)
```

`ol.ip_dict['axi_dma_0']['parameters']['c_sg_length_width']` returned the
*previous* build's 14, and `pynq/lib/dma.py` computes its ceiling from that.
Probable cause is PYNQ's PL server caching parsed metadata keyed on an
overlay name that didn't change; unconfirmed, since the workaround made it
moot.

Two failed fixes preceded the working one, and both failed the same way —
silently. The first gated everything on `dma.buffer_max_size` and returned
before touching `sendchannel._max_size`, which is what `transfer()` actually
tests. The second trusted `ip_dict` over the file. The lesson worth keeping:
**a workaround that can silently do nothing will**, so
`unlock_dma_transfer_size()` now prefers the `.hwh`, falls back to `ip_dict`
and then to a constant matching the block design, and prints what it found
either way.

### Verified on hardware

```
DMA ceiling: hwh=26 ip_dict=14 -> using 26 bits (67108863 bytes)
PASS minimal          N=8    M=1     PASS reload 1      N=32   M=2
PASS single-beat rows N=8    M=4     PASS reload 2      N=512  M=2
PASS small            N=64   M=4     PASS reload 3      N=128  M=6
PASS medium           N=256  M=8     PASS truncating    N=1024 M=4
PASS unaligned N=100  N=100  M=3     PASS max vector    N=4096 M=2
PASS unaligned N=1    N=1    M=2
Step 05 PASS
```

The cases earn their place: the unaligned ones exercise the driver's
zero-padding (the contract most likely to be got wrong), the three reloads
prove the kernel returns to its vector-loading state with a re-learned row
length and no reset, and `truncating` confirms the 48→32-bit truncation
matches a Python-int reference.

### Performance: host overhead dominates, by two orders of magnitude

Every case took **~0.55 ms wall clock regardless of size** — six PYNQ calls,
three `transfer` and three `wait`, at roughly 90 µs each. Note what is *not*
in that figure: the timer starts after `allocate()` and after the buffers are
filled, so the overhead is DMA arming and polled completion through Python,
not buffer allocation. It cannot be amortised away by reusing buffers. The
largest, 4096×2 = 8192 MACs, is
1024 cycles ≈ 10 µs of actual compute inside 560 µs, i.e. under 2% duty
cycle. The best figure measured was 15 MMAC/s against a ~800 MMAC/s kernel
ceiling.

This is the single most useful number step 05 produced, and it points
straight at step 07: chaining layers in the fabric, so one host round trip
covers a whole network rather than one layer, is worth far more than any
amount of kernel optimisation.

---

## Step 06 walkthrough: UIO + DMA buffers

The contract — what replaces each PYNQ call, and why — is
`spec/step06_uio_dma.md`. This is what happened on the board, 2026-12-03,
all on the 22.04 card. Mid-step, the project was settled to stay on 22.04
until step 08: PYNQ is still useful there as a fallback, and nothing in
steps 07–08 needs a newer OS. So the planned 24.04 run is deferred, not done.

### Two stages, so a failure has one cause

Stage A let PYNQ load the bitstream (the known-good path) and ran the new
driver after PYNQ exited. Stage B dropped PYNQ entirely: `bootgen` turns the
`.bit` into a `.bit.bin` (`make bin_step06`), and `load_bitstream.sh` hands
it to the kernel's `fpga_manager`. Stage A passed first time:
u-dma-buf v5.9.0 built on the board, buffers at 0x36700000–0x36D00000 (below
the DMA's 2 GB reach), eleven cases, `Step 06 PASS`.

### PYNQ runs the PL at 150 MHz

The spec had one open question for stage B: `fpga_manager` doesn't set the
PL clock, PYNQ does, so what clock would stage B get? `pl_clock.py` read the
registers after stage A's PYNQ load and found the real problem was on
PYNQ's side:

```
PL0_REF_CTRL=0x01010A00: src=IOPLL div0=10 div1=1 clkact=1
IOPLL_CTRL=0x00015A00  ->  FBDIV 90, DIV2: 33.333 * 90 / 2 = 1500 MHz
```

The block design assumes a 1000 MHz IOPLL (`FBDIV=60`), so the `.hwh`
carries divisors 10 × 1. PYNQ writes those without looking at the real
PLL, and 1500 / 10 = 150 MHz. The kernel's `clk_summary` said 100 MHz
throughout, and that was misleading: it caches the firmware's boot setting
(15 × 1) and never saw PYNQ's direct register write. Read the register,
not `clk_summary`. `pl_clock.py` now ends with a `VERDICT:` line.

The upside was that stage B gets the right clock *because* nothing touches
it. After a reboot, before and after the `fpga_manager` load: 15 × 1 =
100 MHz, `VERDICT: OK`.

### The silent timeout: PS master port width

Stage B's first run loaded the bitstream, reset the DMA, started both
channels, then timed out on the first transfer with `DMASR=0x00000000`. No
error bits, not halted. The cause was FPD_SLCR `AFI_FS=0x0`: the PS side of
`M_AXI_HPM0_FPD` at 32 bits against the design's 128. At that width only
registers in the first 32-bit lane of each 128-bit word take a write.
`DMACR` sits at 0x00 and 0x30, so reset and run worked. `SA` (0x18) and
`LENGTH` (0x28) don't, so the DMA never got a transfer. Writing `0x200` by
hand fixed it, and `ps_port_width.py` now does that inside
`load_bitstream.sh`, reporting what it found and did on every path.
`uio_dma_test.py` refuses to start if the width is wrong, so the silent
timeout can't recur.

A first version of `ps_port_width.py` reported HPC0 as 32-bit. Its AFIFM
registers encode width the opposite way round from `AFI_FS` (0 = 128-bit).
`0x3B0` is 128, and the working DMA agreed.

### What PYNQ's base overlay was quietly providing

After the next reboot, `AFI_FS` was *already* `0x200` before anything of ours
ran, and the UIO node the driver had used every time, `/dev/uio4 "fabric"`,
was there again. Both turned out to come from PYNQ's base overlay `pynq.dtbo`,
inserted after boot by `insert_dtbo.py`: it has a `fabric@A0000000`
generic-uio node (with a PL interrupt) and an `afi0` node whose
`config-afi` programs the port widths. So "PYNQ-free" stage B had been
leaning on PYNQ's overlay, and whether `AFI_FS` was right depended on when
that overlay went in. The same login produced the `insert_dtbo.py`
traceback logged above.

To test what step 06 actually provides, PYNQ's overlay was removed
(`rmdir /sys/kernel/config/device-tree/overlays/pynq`) and `AFI_FS` forced
back to `0x0`. Then, in order:

```
uio_dma_test.py   -> refuses: AFI_FS=0x0, HPM0 not 128-bit
load_bitstream.sh -> HPM0 width: set to 128-bit (wrote 0x200, reads back 0x200)
                     VERDICT: OK -- 100 MHz
uio_dma_test.py   -> Registers: /dev/mem fallback        ... Step 06 PASS
uio_overlay.sh apply
uio_dma_test.py   -> Registers: UIO /dev/uio4 step06-dma ... Step 06 PASS
```

That exercised every path the driver has. `dma_uio.dtso` therefore stays:
with PYNQ's overlay present it is redundant, without it it is the UIO node.

### Alternatives planned on `main`, not taken

Written on `main` on 2026-11-30 without having seen the branch, kept here
as the record. The step was closed with the branch's route instead: a
hand-written `dma_uio.dtso` (one UIO node, nothing else needed) and
`bootgen` via `make bin_step06`, loaded through `fpga_manager` directly.
The generated-overlay / `xmutil loadapp` route below is still the one to
reach for if a design gains several PL peripherals or interrupts, where
hand-writing the overlay stops being trivial. Note that a generated
overlay would not have fixed the HPM0 port width by itself unless it
carried an `afi` node like PYNQ's.

- **Warm-up: step 02's echo register first.** One AXI-Lite register at
  `0xA0000000`, no DMA, so it tests the load path and UIO mapping on their
  own before step 05's DMA adds buffers and cache coherence. Keep it next to
  the PYNQ version (e.g. `sw/step02_axi_lite_echo/echo_test_nopynq.py`) so
  both stay runnable.
- **Bitstream `.bin`:** add `write_bitstream -bin_file` to `build.tcl`. If
  the FPGA manager rejects it, use `bootgen -arch zynqmp -image x.bif
  -process_bitstream bin` (the path AMD's Kria docs use). Both come with Vivado.
- **Device-tree overlay `.dtbo`: generate it, don't hand-write it.** The PC
  has **Vitis 2025.1** as well as Vivado. Export
  `write_hw_platform -fixed -include_bit <design>.xsa` from `build.tcl`, then
  run the Vitis device-tree generator (SDT flow: `sdtgen` + `lopper`; or XSCT
  `createdts -overlay`) to get `pl.dtsi`, with addresses and PL clocks taken
  from the design. Then change the custom IP's `compatible` to
  `"generic-uio"` with a scripted `sed`. The 22.04 card's cmdline has
  `uio_pdrv_genirq.of_id=generic-uio`; check the 24.04 card has it too.
  Compile on the board: `dtc -@ -O dtb -o pl.dtbo pl.dtsi`.
- **Board app folder:** `/lib/firmware/xilinx/<app>/` with the `.bin`,
  `.dtbo` and `shell.json` (`{"shell_type":"XRT_FLAT","num_slots":"1"}`), then
  `sudo xmutil unloadapp && sudo xmutil loadapp <app>`. Unload before
  switching between this and a PYNQ `Overlay`.
- Checked on the 22.04 card on 2026-11-30: `xmutil`, `fpgautil`, `dtc`, the
  `uio_pdrv_genirq` module and the `generic-uio` boot argument are all
  present. Not checked on the 24.04 card yet.

### Performance

0.07–0.10 ms per layer through the DMA registers directly, against step
05's ~0.55 ms through PYNQ, and the same at 150 and 100 MHz, so still
host-bound. Dropping PYNQ's call overhead bought 5–7×; the case for
chaining layers in the fabric (step 07) is unchanged.

---

## Upcoming Steps

| # | Goal |
|---|------|
| 7 | Activation + chaining (see above) |
| 8 | ML inference — full MLP end-to-end |

---

## Future Ideas (beyond step 8)

Not part of the current roadmap — captured so they aren't lost, to revisit
once step 8 closes out this project's stated goal. See
`docs/future-ideas.html` for the diagrammed version of the same three
ideas below.

### DPU-accelerated object-tracking pan-tilt camera

A different flavor of project: instead of a from-scratch RTL accelerator,
use AMD's prebuilt DPU (already installed on the board via `pynq-dpu`,
pulled in by the Kria-PYNQ installer for KR260 — see `install.sh`'s KR260
branch). A USB3 UVC webcam (no MIPI CSI-2 work needed — see
`docs/xilinx-tools.md`/earlier camera discussion) feeds frames to a small
pretrained detector (MobileNet-SSD or YOLO-tiny) to find a person or ball
in frame, driving two servos to keep it centered. Natural extension:
mount on a wheeled chassis and drive toward the tracked target instead of
just panning/tilting — closer to the board's "Robotics Starter Kit"
branding.

Hardware notes from that discussion, given prior model-airplane building
experience (comfortable with servos, light airframes, basic fabrication):
- Standard hobby servos (metal-gear micro servos, e.g. MG90S-class) for
  pan-tilt; build/3D-print the bracket rather than buying a pre-made one
- **Drive servos via an I2C PWM driver board (PCA9685), not the KR260's
  GPIO directly** — Linux software PWM has too much jitter for smooth
  servo motion; this is the standard fix, worth doing from the start
- For a driving chassis later: DC gear motors + a simple dual H-bridge
  driver board; build the chassis rather than buying a turnkey kit
- Give motors/servos their own battery/BEC — their current draw can brown
  out the board if sharing its supply naively

Tradeoff versus the main project: leans on Xilinx's DPU IP and Vitis-AI
toolchain rather than hand-written RTL, so it's a different skill than
steps 1-7 exercise — much faster to a fun, demoable result, less "built
from scratch."

### R5 (RPU) real-time control

The Zynq UltraScale+'s RPU — a dual-core Cortex-R5F, separate from the
APU/PS this project uses — sits idle. Usable via OpenAMP/remoteproc: Linux
on the APU loads firmware onto an R5 core, the two talk over shared memory
via RPMsg. Would fit a genuinely real-time control task (deterministic
sensor polling, motor control) that Linux's scheduler can't guarantee —
relevant if the pan-tilt/chassis idea above needs tighter timing than
Python-on-Linux can give it. Requires pulling in Vitis for R5 firmware, a
toolchain this project hasn't needed so far. Not scoped further; noted
only as a possible answer if timing jitter becomes a real problem in a
future robotics project.

### Direct control instead of PYNQ, paired with an Ubuntu 24.04 move

Step 05's performance numbers (see above) showed `~0.55ms` per call
regardless of transfer size — six PYNQ/Python calls at ~90µs each,
dwarfing actual PL compute by two orders of magnitude. A lower-level
driver (raw C against `/dev/uio`/mmap, or XRT's C++ API directly, per the
PYNQ-alternatives discussion earlier) would claw most of that back, if a
future use case (e.g. the robotics control loop above) ever needs it.

Planned staging, not a change to the current roadmap:

1. **Finish steps 1-7 on Kria-PYNQ, staying on Ubuntu 22.04.** This is the
   proven, working path documented throughout this file — no reason to
   destabilize it mid-roadmap.
2. **Only after that, move to Ubuntu 24.04 and the direct-control
   approach together, not separately.** The two are linked by necessity,
   not just preference: `Kria-PYNQ`'s `install.sh` (v3.0) hard-gates on
   the Ubuntu version —
   ```bash
   case $DISTRIB_RELEASE in
       20.04) echo "...not compatible..."; exit 1 ;;
       22.04) echo "...version match..." ;;
       *) echo "Incompatible version of Ubuntu..."; exit 1 ;;
   esac
   ```
   — so it refuses to run on 24.04 outright (unless a newer Kria-PYNQ
   release has since added support, worth checking at the time). Bypassing
   PYNQ's venv/installer entirely via direct hardware access sidesteps
   that gate completely, since it never depends on `Kria-PYNQ`'s installer
   or its Ubuntu-22.04-pinned venv.

Not scoped further — a direction to come back to once step 8 closes out
the stated project goal, not before.
