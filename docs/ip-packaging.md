# Packaging SystemVerilog as a Vivado IP core

How `rtl/<step>/<module>.sv` becomes something the block-design canvas can
place. Consolidates what was previously scattered across
`docs/vivado-gui-session.md`'s packaging note and `docs/xilinx-tools.md`'s
"IP packaging gotchas" section, plus what's only ever lived in the
`package_ip.tcl` scripts themselves. Those two docs still own their other
material (the GUI session procedure; the Zynq UltraScale+ block-design
gotchas) — this one owns the packaging step specifically.

## Why this step exists at all

The block-design canvas (IP Integrator) places IP-XACT components, not raw
source files. A plain `.sv` file never shows up in the IP catalog — it has
to be wrapped into a `component.xml` (plus generated `xgui/` customization
files) first. `ipx::package_project` does that wrapping, inferring as much
as it can from the module's ports.

Per `CLAUDE.md`'s workflow, packaging is scripted and committed —
`vivado/<step>/package_ip.tcl` — not a one-off GUI action. The *packaged
output* (`component.xml`, `xgui/`) is regenerated into
`build/<step>/ip_repo/`, gitignored, same tier as the scratch Vivado
project; only the script that produces it is checked in.

```bash
make package_step05      # -> build/step05_linear_layer/ip_repo/component.xml
```

## The SystemVerilog boundary: ports plain, internals not

`xvlog --sv` (simulation) accepts far more SystemVerilog than the IP
packager tolerates. Packaging a module with SV constructs on its port list
warns `19-5101` about SystemVerilog top files, and the result may not be
usable in IP Integrator even if packaging itself doesn't hard-fail.

The convention (`CLAUDE.md`'s Conventions section) splits the difference:

- **Ports and parameters stay plain Verilog-compatible** — no packed
  structs, interfaces, or enums on the boundary. Just `wire`/`reg`-typed
  ports, scalar parameters.
- **Internals use SystemVerilog freely** — `logic` instead of `reg`/`wire`,
  `always_ff`/`always_comb` instead of bare `always @(posedge ...)`/
  `always @(*)`. This buys tool-checked latch/sensitivity-list errors
  instead of silent inference, for zero synthesis difference (`logic` vs
  `reg` produces identical hardware).

Steps 02 and 04 predate this convention and are plain Verilog-2001
throughout — left alone rather than retrofitted, since there's no benefit
to editing working, already-verified RTL just to update its style.

## Interface inference: a naming convention, not a declaration

`ipx::package_project` infers AXI bus interfaces purely from port name
prefixes — there's no attribute or comment that declares "this is AXI4":

| Port prefix | Inferred as |
|---|---|
| `S_AXI_*` (step 02's echo register) | `xilinx.com:interface:aximm:1.0`, slave |
| `s_axis_*` / `m_axis_*` (steps 04–05) | `xilinx.com:interface:axis:1.0` |
| `aclk` | the interface's clock |
| `aresetn` | active-low reset (inferred from the trailing `n`) |

Get the naming right and both the AXI4-Lite and AXI4-Stream cases infer
cleanly with no manual interface wiring — this part generally just works.

## The gotcha that doesn't just work: clock association

Interface *inference* is reliable; clock *association* isn't. Packaging a
module with both an `s_axis` and `m_axis` stream associates `aclk` with
only the **master** stream by default — watch for the packaging log's
`IP_Flow 19-4728` message naming just `m_axis`. Left alone, IP Integrator
doesn't know `aclk` also clocks the slave stream, and Connection Automation
has less to work with later — the same *class* of silent gap as step 03's
disabled PS slave port: nothing errors, something just doesn't get wired.

Fix explicitly in `package_ip.tcl`, after `ipx::edit_ip_in_project`:

```tcl
foreach busif {s_axis m_axis} {
    ipx::associate_bus_interfaces -busif $busif -clock aclk [ipx::current_core]
}
```

Two things that make this easy to get subtly wrong rather than cleanly
failing:

- **`associate_bus_interfaces` doesn't validate the interface name** — it
  *appends* whatever string it's handed rather than erroring on a bad one.
  Passing `S_AXIS` when the inferred interface is lowercase `s_axis`
  produces the junk list `m_axis:s_axis:S_AXIS:M_AXIS`, not an error. Match
  the case in `component.xml` exactly (lowercase, for the `s_axis_*` /
  `m_axis_*` naming convention above).
- **The reset needs the same explicit treatment**, tied to the clock
  interface rather than the bus interfaces directly:
  ```tcl
  set clk_if [ipx::get_bus_interfaces aclk -of_objects [ipx::current_core]]
  set assoc_reset [ipx::get_bus_parameters ASSOCIATED_RESET -of_objects $clk_if -quiet]
  if {$assoc_reset eq ""} {
      set assoc_reset [ipx::add_bus_parameter ASSOCIATED_RESET $clk_if]
  }
  set_property value aresetn $assoc_reset
  ```

## The full shape, in order

Every step's `package_ip.tcl` (steps 02, 04, 05) follows the same sequence.
Abbreviated/generic here — see the actual scripts for the real thing:

```tcl
# 1. Scratch project containing just the RTL to package — nothing else.
create_project <name>_pkg $proj_dir -part xck26-sfvc784-2LV-c -force
add_files -norecurse [file join $repo_root rtl/<step>/<module>.sv]
set_property top <module> [current_fileset]
update_compile_order -fileset sources_1

# 2. Package. -import_files copies the RTL into the IP-XACT component so
#    the packaged core doesn't depend on rtl/ staying in place relative to
#    build/ — rtl/ remains the source of truth either way, since this
#    output is itself regenerated by this same script every time.
ipx::package_project -root_dir $ip_repo_dir -vendor user.org -library user \
    -taxonomy /UserIP -import_files -set_current false

# 3. Re-open the just-packaged core to edit metadata and fix associations.
ipx::unload_core [file join $ip_repo_dir component.xml]
ipx::edit_ip_in_project -upgrade true -name tmp_edit_project \
    -directory $ip_repo_dir [file join $ip_repo_dir component.xml]

set_property vendor kr260intro.local [ipx::current_core]
set_property description {...} [ipx::current_core]
set_property core_revision 1 [ipx::current_core]

# 4. Fix what inference got only partially right (see clock association above).

# 5. Finalize and write back.
ipx::create_xgui_files [ipx::current_core]
ipx::update_checksums [ipx::current_core]
ipx::check_integrity [ipx::current_core]
ipx::save_core [ipx::current_core]
ipx::move_temp_component_back -component [ipx::current_core]

close_project -delete
close_project -delete
```

**`ipx::check_integrity` passing is not the same as the IP being usable.**
It checks the component is well-formed IP-XACT, not that the interfaces
are associated the way IP Integrator needs — the clock-association gotcha
above checks clean while still leaving a stream's clock unassociated. Read
the inference/association messages during packaging, not just the final
integrity-check result.

## Other things that show up in the packaging log, and don't matter

**Localparams referenced by internal wires trigger a parser warning** —
`IP_Flow 19-587: HDL port or parameter '<wire>' has a dependency on the
module local parameter ... '<NAME>'`. Harmless, but it repeats on every
packaging run; it goes away if the localparam is replaced by a plain
signal, which is worth doing in code that's going to be packaged
repeatedly just to quiet the noise.

## Parameterized IP: nothing keeps the block design in sync

Step 05's `linear_layer` parameterizes its stream width
(`LANES * DATA_WIDTH` in, `OUT_WIDTH` out). Packaging captures whatever the
RTL declares, correctly — but if a parameter is later overridden inside IP
Integrator (not at packaging time, but when the IP is dropped into a block
design), `TDATA`'s width follows it there too. Nothing checks that the AXI
DMA's own stream-width setting still matches. Changing a packaged IP's
parameter is a two-place edit — the IP's customization, and whatever
upstream/downstream width it was previously matched to — and only the
first half has any tooling feedback if you get it wrong.

## Where this fits in the bigger workflow

Packaging only produces something the catalog can see — it still needs to
be dropped into a block design and wired, which is a GUI step covered in
`docs/vivado-gui-session.md` ("Before opening the GUI" / step 5 of "In the
GUI"). Gotchas specific to the *block design* (as opposed to packaging)
that commonly surface once a packaged kernel actually meets the Zynq PS —
clock/reset landing correctly, the PS's HP slave ports, Connection
Automation's limits on AXI4-Stream — are in `docs/xilinx-tools.md`'s
"Block design gotchas" and "IP packaging gotchas" sections.

Reference, working examples in this repo:

| Step | `package_ip.tcl` | Interface shape |
|---|---|---|
| 02 | `vivado/step02_axi_lite_echo/package_ip.tcl` | AXI4-Lite (`S_AXI_*`), plain Verilog |
| 04 | `vivado/step04_dot_product/package_ip.tcl` | AXI4-Stream (`s_axis`/`m_axis`), first to need explicit clock/reset association |
| 05 | `vivado/step05_linear_layer/package_ip.tcl` | AXI4-Stream, parameterized width |
