# Project: Kria KR260 Custom Accelerator

## Platform

- **Board**: Xilinx Kria KR260 Robotics Starter Kit
- **SoC**: Zynq UltraScale+ MPSoC (ZU5EV)
  - PS (Processing System): Quad-core ARM Cortex-A53 running Ubuntu
  - PL (Programmable Logic): UltraScale+ FPGA fabric
- **OS**: Ubuntu on the PS (ARM64). Two SD cards share one boot firmware:
  - **Ubuntu 22.04 Desktop** (kernel 5.15) with Kria-PYNQ (PYNQ 3.0.1): steps 01–05 run here
  - **Ubuntu 24.04 Server + desktop** (kernel 6.8): no PYNQ — Kria-PYNQ's installer refuses
    anything but 22.04. Step 06's PYNQ-free driver should run here too, but is untested: the
    project stays on the 22.04 card until step 08 (decided 2026-12-03)
- **Boot firmware**: v1.05 in QSPI Image A (active), v1.04 in Image B. v1.08 broke PYNQ
  `allocate()` on 22.04. Board-level setup, firmware, CMA and the two-card setup are documented
  in the separate `kriasetup` repo (`docs/firmware-updates.md`, `docs/dual-sd.md`,
  `docs/pynq.md`, `docs/cma.md`) — check there before debugging the board itself

## Project Goal

Build a custom ML inference accelerator in the PL, driven from Python on the PS. Steps 01–05 use PYNQ; step 06 makes PYNQ optional (UIO + u-dma-buf + direct DMA registers), because Kria-PYNQ is tied to Ubuntu 22.04 (standard support ends 2027-04). Development is stepwise — each milestone is a working, testable system before moving to the next.

## Key Concepts

- The PS runs Ubuntu + PYNQ and acts as the host/controller
- The PL contains the custom RTL accelerator logic
- PS-PL communication uses AXI interfaces:
  - **AXI4-Lite**: control/status registers (start, done, config)
  - **AXI4 / AXI4-Stream + DMA**: bulk data transfer (weights, activations)
- PYNQ loads bitstreams as overlays and exposes PL registers/DMA to Python

## Toolchain

- **RTL**: Verilog or SystemVerilog
- **Synthesis/Implementation**: Vivado 2025.1, installed at `/opt/Xilinx/2025.1/Vivado/`
- **Simulation**: Vivado `xsim` (bundled with Vivado)
- **Vitis 2025.1** is also installed on the PC: used for the device-tree generator (`.xsa` → `pl.dtsi`) from step 06 on
- **PS software**: Python on Ubuntu ARM64 — via PYNQ (steps 01–05), or system `python3` + numpy with UIO / u-dma-buf (step 06 onwards where possible)
- **Integration**: PYNQ overlay flow (`.bit` + `.hwh`), Xilinx DMA IP

To activate the toolchain in a shell session:
```bash
source /opt/Xilinx/2025.1/Vivado/settings64.sh
```
This puts `vivado`, `xvlog`, `xelab`, `xsim`, etc. on PATH. Add to shell config or run before invoking any Vivado/xsim commands.

Key identifiers for the KR260:
- Device part: `xck26-sfvc784-2LV-c`
- Board part: `xilinx.com:kr260_som:part0:1.1`

## Development Milestones (planned)

1. **Environment** — PYNQ installed on KR260, Vivado targeting the board, "hello overlay" bitstream loads cleanly
2. **AXI-Lite passthrough** — trivial RTL (echo register) controlled from Python; validates the PS-PL control path
3. **DMA data path** — move a buffer PS→PL→PS via AXI DMA; validates bulk transfer
4. **Compute kernel v1** — vector dot product or MAC array in RTL, driven by DMA, verified numerically from Python
5. **Linear layer** — matrix-vector multiply; the core of a neural network dense layer
6. **UIO + DMA buffers** — drive step 05's bitstream without PYNQ: UIO register access, u-dma-buf buffers, AXI DMA registers by hand, bitstream via fpga_manager; runs on Ubuntu 22.04 and 24.04 (inserted 2026-11-29; later steps renumbered)
7. **Activation + chaining** — ReLU (or similar) in PL, layer-to-layer data flow without returning to PS
8. **ML inference** — run a small model (e.g. MLP) end-to-end on the accelerator from Python

## Vivado: CLI vs GUI

The goal is a fully scripted, reproducible build. The GUI is used as a one-time scaffolding tool.

**Fully CLI / scripted:**
- RTL source (Verilog/SystemVerilog) — plain text files
- Simulation — `xvlog`/`xelab`/`xsim` or Verilator via Makefile
- Synthesis, implementation, bitstream — `vivado -mode batch -source build.tcl`
- Constraints (`.xdc`) — plain text
- Python/PYNQ code on the PS

**GUI needed once per milestone that introduces new IP:**
- **Block Design (IP Integrator)** — wire up Zynq PS, AXI Interconnect, AXI DMA, custom IP. The Zynq PS block has hundreds of settings; configure in GUI, then `File → Export Block Design as TCL`. That script recreates the design headlessly and generates the `.hwh` PYNQ needs.
- **IP Packager** — package custom RTL as a Vivado IP core for the block design; export to TCL after first use. The packager should **reference** RTL files from `rtl/`, not copy them, so `rtl/` stays the single source of truth. Export the packaging steps as `package_ip.tcl` (next to `build.tcl` under `vivado/<step>/`) — the packaged IP output itself (`component.xml`, `xgui/`, etc.) is generated, not committed; see Directory Layout.

**Workflow per milestone:**
1. Configure new IP blocks in the Vivado GUI (one-off)
2. Export block design as TCL → commit the script, not the project dir
3. All iteration (RTL edits, re-synthesis, re-sim) runs from CLI

The step-by-step procedure for both the GUI session and the simulation loop
is in `docs/vivado-gui-session.md` — follow it rather than reconstructing it
from a previous step's TCL. Zynq UltraScale+ traps that cost time before are
in `docs/xilinx-tools.md` → Block design gotchas.

An exported block-design TCL may be hand-edited to prototype a small change,
but it must validate headlessly before being believed, and a later GUI export
**overwrites the file wholesale** — never merge an export into hand edits.

`build.tcl` sources the **committed** block-design TCL, never the GUI's
project. After any GUI session, confirm with `git status` that the export
actually changed that file — if it didn't, the next build silently succeeds
from the old script and the bitstream won't reflect the session at all.

## Directory Layout

- `rtl/` — RTL source (Verilog/SystemVerilog), organized by module
- `sim/` — testbenches and simulation scripts
- `sw/` — Python host code and PYNQ notebooks/drivers
- `vivado/` — TCL scripts to recreate the Vivado project; no generated files committed
- `constraints/` — XDC constraint files
- `spec/` — one design spec per milestone with custom RTL, `spec/<step>.md`.
  The contract the design implements and why it has that shape; written
  alongside the RTL and kept current with it. See "Design specs" below
- `docs/` — reference docs (board setup, Xilinx tooling, PYNQ internals) — not step-specific, read once and reused across milestones
- `build/` — everything Vivado generates, gitignored entirely. Per step:
  `build/<step>/_vivado_project/` (scratch project state — runs, cache, IP
  output products), `build/<step>/ip_repo/` (packaged custom IP, output of
  `package_ip.tcl` — same tier as `_vivado_project/`, never a top-level
  source dir), and the final deliverables `build/<step>/*.bit` + `*.hwh`
  copied out for board deploy.

## Conventions

- Do not commit Vivado-generated files: `.xpr`, `project.runs/`, `project.cache/`, IP output products, bitstreams
- Each milestone gets its own subdirectory under `rtl/`, `sim/`, and `sw/` so previous steps stay runnable
- Every milestone with custom RTL gets a self-checking testbench under `sim/<step>/`, runnable standalone through `xvlog`/`xelab`/`xsim` with no Vivado project — it prints a single `=== TB PASS ===` / `=== TB FAIL ===` line, so passing never depends on reading a waveform
- Keep module ports and parameters plain Verilog-compatible (no packed structs, interfaces, or enums on the boundary) even when the internals use SystemVerilog — the IP packager only partially supports SystemVerilog top files
- Module internals use SystemVerilog: declare signals `logic` rather than `reg`/`wire`, and write `always_ff` / `always_comb` rather than bare `always @(posedge ...)` / `always @(*)`. The point is the tools then error on an accidental latch or an incomplete sensitivity list instead of silently inferring one; `logic` vs `reg` is no difference in synthesized hardware. Ports stay `wire`/`reg` per the rule above. Steps 02 and 04 predate this convention and are Verilog-2001 throughout — leave them alone unless they're being edited for another reason.
- Each step's Makefile targets follow the same names: `sim_step<NN>`, `package_step<NN>`, `bd_step<NN>` (scratch project for GUI work), `validate_step<NN>` (block design only, no synthesis), `step<NN>` (full bitstream)
- `build.tcl` takes `-tclargs validate` to source the block design, validate, and stop — a ~1 minute check on a block-design change instead of a ~20 minute build. Run it on any exported or edited BD script before a full build
- The block design's name must match `design_name` in that step's `build.tcl`; the build globs for `<design_name>.bd` and its `.hwh`
- Bitstreams and `.hwh` files are build artifacts — generate locally, deploy to board manually or via script
- Every board-side **PYNQ** script must run through `sw/run_pynq.sh`, not a bare `sudo .../python3`. `sudo` and systemd both skip the login-shell environment PYNQ depends on (`XILINX_XRT`, venv-first `PATH`) — see `docs/pynq-venv.md`. Deploy `run_pynq.sh` alongside each step's driver script and invoke it as `./run_pynq.sh <script.py>`. Exception: PYNQ-free scripts (step 06's `uio_dma_test.py`, `pl_clock.py`, `ps_port_width.py`) run with system `python3` as root (`sudo python3 …`) and must not import `pynq`. See `spec/step06_uio_dma.md`
- PS-side state the bitstream can't carry, on firmware v1.05: **without PYNQ**, the PS master port width (`AFI_FS`) must be set by `ps_port_width.py`. PYNQ's base overlay `pynq.dtbo` sets it, and also provides the `fabric` UIO node; it's inserted after boot, so don't rely on either. **With PYNQ**, the PL clock comes out at 150 MHz for a 100 MHz design, because PYNQ writes the `.hwh` divisors against the firmware's 1500 MHz IOPLL. Check `pl_clock.py`'s `VERDICT:` after any load. See `spec/step06_uio_dma.md` §4
- Any AXI DMA instance gets **Width of Buffer Length Register (`c_sg_length_width`) = 26**. The default is 14, i.e. a 16383-byte cap on a single transfer, and where `TLAST` delimits a packet that cap is hard — a packet cannot be split across two `transfer()` calls without ending it early. See `docs/xilinx-tools.md`
- Export a block design with `write_bd_tcl -force <abs path>` from the GUI's Tcl Console, never the File → Export dialog. The dialog defaults to the project directory and has silently written there on two milestones while the repo path stayed empty
- A board-side workaround must **report what it did**, on every path including the one where it does nothing. Two step-05 fixes for PYNQ's stale DMA ceiling failed identically and silently, costing three board round trips to distinguish "didn't apply" from "applied and didn't help"

## Design specs: `spec/<step>.md`

Every milestone that introduces custom RTL gets a spec. It is the reference
for anyone — including a future session — changing that RTL or writing a
driver against it, and it is written **with** the design, not after it.

A spec covers: the goal and the explicit non-goals; the module interface
(ports, parameters) and what changing a parameter obliges you to change
elsewhere; the stream/register protocol; the numeric contract (widths,
signedness, truncation or saturation) that any reference model must
reproduce; what the PS-side driver must guarantee; the microarchitecture in
enough detail to explain the flow control; the performance and resource
budget with the bottleneck named; the verification plan and what only
hardware can cover; and the known limits with what they imply for later
steps. Alternatives that were considered and rejected belong here too, with
the reason — that is the part which is otherwise lost.

The three documents divide as:

- **`spec/<step>.md`** — what the design must do, and why it is shaped that
  way. Durable, kept current, survives the milestone.
- **`STATUS.md`** — what happened building it: the walkthrough, the gotchas
  hit, the decisions taken along the way, hardware results. Durable, append
  a section per milestone, never trimmed.
- **`TODO_NEXT.md`** — where work stopped and the exact next commands.
  Ephemeral, rewritten wholesale, deleted when the milestone closes.

When they overlap, the spec states the contract and `STATUS.md` links to it
rather than restating it.

## Session Handoff: `TODO_NEXT.md`

A scratch handoff file for pausing mid-milestone — ending a session, or going
off to run something manually (a GUI session, a board test). It covers the
**current step only** and carries no history of previous ones.

- Written when work stops mid-step: what's done and verified, what's written
  but never run, what's not started, and the exact next commands
- Rewritten wholesale each time, not appended to
- **Deleted when the milestone closes.** Anything durable in it — how the
  pipeline fits together, decisions and their rationale, issues hit and how
  they were resolved — moves into that step's `STATUS.md` walkthrough
- Not a task list that accumulates. If it describes a step that's already
  merged, it's stale and should have been deleted

`STATUS.md` is the permanent record; `TODO_NEXT.md` is the sticky note on top
of it. They will briefly overlap while a step is in flight — that's expected,
and resolved by deleting the sticky note, never by trimming `STATUS.md`.

## Git Workflow

- Main branch: `main`
- Each milestone is developed on a feature branch (e.g. `step/01-environment`, `step/02-axi-lite-echo`)
- Merge to `main` when the milestone is complete and working
