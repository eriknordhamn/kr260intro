# Step 06: how the bitstream is loaded and the accelerator is driven, without PYNQ

A walkthrough of what happens between power-on and a matrix-vector result coming back from
the PL, using step 06's scripts on the 22.04 card. Each stage says which kernel interface it
uses and what it leaves behind for the next one. General Linux background (device tree,
`mmap`, CMA, physical vs virtual addresses) is in `docs/linux-stack.md`. The contract and the
reasons behind each choice are in `spec/step06_uio_dma.md`, and what happened on the board is
in `STATUS.md` → Step 06 walkthrough. Diagrammed version: `docs/step06-load-and-access.html`.

## 1. What is being driven

Step 05's bitstream, unchanged. The PL contains two things: an **AXI DMA** and the
**linear-layer kernel** sitting between the DMA's two stream channels.

```
            PS (A53, Linux)                                    PL
  ┌────────────────────────────┐                ┌────────────────────────────────────┐
  │ CPU ── M_AXI_HPM0_FPD ─────┼── 128-bit ────▶│ AXI-Lite: DMA registers @0xA0000000│
  │                            │                │                                    │
  │ DDR ◀── S_AXI_HPC0_FPD ────┼── 128-bit ◀────│ DMA M_AXI (reads/writes DDR)       │
  └────────────────────────────┘                │   MM2S ──stream──▶ linear layer    │
                                                │   S2MM ◀──stream── (8 int16 lanes) │
                                                └────────────────────────────────────┘
```

- The kernel has **no registers of its own**. Its only interface is the stream: the vector
  arrives as one packet, the weight rows as a second, and one int32 per row comes back
  (`spec/step05_linear_layer.md` §3). Row length and row count are implied by where `TLAST`
  falls.
- So "accessing the accelerator" means programming the **DMA**: two ports, two jobs.
  - The CPU writes the DMA's registers through `M_AXI_HPM0_FPD` (PS master → PL).
  - The DMA moves the data itself through `S_AXI_HPC0_FPD` (PL master → DDR), using
    **physical** addresses.

Everything below exists to make those two paths work from a plain Python script: a
bitstream in the PL, the PS set up to match it, buffers the DMA can reach, and a way to reach
the registers.

## 2. The sequence at a glance

| # | Stage | Script | Kernel interface used | Leaves behind |
|---|---|---|---|---|
| 0 | Boot | — (boot firmware v1.05) | — | PS clocks set: IOPLL 1500 MHz, **pl_clk0 = 100 MHz** (15 × 1). HPM0 width **32-bit**. PL empty or holding the starter-kit design |
| 1 | DMA buffers | `setup_udmabuf.sh` | `insmod u-dma-buf.ko` | `/dev/udmabuf0..2` (1 MB, 4 MB, 1 MB of contiguous CMA memory), physical addresses in sysfs |
| 2 | Bitstream + PS setup | `load_bitstream.sh` | `fpga_manager` sysfs; `/dev/mem` for two PS registers | PL configured. HPM0 set to **128-bit** (`ps_port_width.py`). Clock checked (`pl_clock.py`) |
| 3 | Register window | `uio_overlay.sh apply` | configfs device-tree overlay → `uio_pdrv_genirq` | `/dev/uioN` mapping the DMA's 64 KB register window |
| 4 | Run | `uio_dma_test.py` | `mmap` of `/dev/uioN` and `/dev/udmabufN` | Results, checked against a Python reference |

Stages 1 and 3 can run in either order. Stage 2 must come before stage 4: touching the
register window with no PL design behind it may hang the bus rather than fail cleanly.

## 3. Stage 1: buffers the DMA can use (`setup_udmabuf.sh`)

The DMA reads and writes DDR by **physical address**, and in simple (non-scatter-gather)
mode it needs one physically contiguous region per transfer. A normal Python array is
neither: it is virtually contiguous, physically scattered, and its physical address is hidden
from user space.

`u-dma-buf` is a small out-of-tree kernel module (github.com/ikwzm/udmabuf) that fixes this.
The script builds it once against the running kernel's headers, then loads it with three
sizes as module parameters:

```
insmod u-dma-buf.ko udmabuf0=1048576 udmabuf1=4194304 udmabuf2=1048576
```

For each region, the module allocates contiguous memory from the CMA pool and creates:

- `/dev/udmabufN`: a device file that maps the region into your process with `mmap`.
- `/sys/class/u-dma-buf/udmabufN/phys_addr` and `.../size`: the facts the DMA needs.

The roles are fixed: `udmabuf0` holds the vector, `udmabuf1` the weights, `udmabuf2` the
results. On the board they came out at `0x36700000`, `0x36800000` and `0x36C00000`.

Two properties the driver relies on:

- **Below 2 GB.** The DMA's master port only reaches `HPC0_DDR_LOW` (0–2 GB) in this block
  design. The driver refuses a buffer that ends above `0x80000000` rather than let the DMA
  silently miss it.
- **Uncached.** The driver opens `/dev/udmabufN` with `O_SYNC`, which makes u-dma-buf map it
  uncached. CPU writes go straight to DDR before the DMA reads them, and DMA writes are
  never hidden behind stale cache lines. No flush or invalidate is needed, unlike PYNQ's
  `flush()` / `invalidate()`. The cost is slow CPU access to the buffer, which doesn't matter
  at these sizes.

The module doesn't survive a reboot, so run the script after every boot.

## 4. Stage 2: loading the bitstream and setting up the PS (`load_bitstream.sh`)

### 4.1 The bitstream itself

Vivado's `.bit` file starts with a text header (design name, date, part). The kernel's
loader wants raw configuration data, so on the dev machine `make bin_step06` runs
`bootgen -arch zynqmp -process_bitstream bin` to produce `linear_layer_accel.bit.bin`.

On the board, the loader is the kernel's **FPGA manager**, driven entirely through sysfs:

```
cp linear_layer_accel.bit.bin /lib/firmware/
echo 0 > /sys/class/fpga_manager/fpga0/flags            # 0 = full bitstream
echo linear_layer_accel.bit.bin > /sys/class/fpga_manager/fpga0/firmware
cat /sys/class/fpga_manager/fpga0/state                 # "operating"
```

Writing the file name triggers the load. The kernel finds the file in `/lib/firmware` and
passes it to the platform firmware, which configures the PL. After that, the DMA and the
kernel exist in the fabric. If a Kria starter-kit app is loaded with `xmutil`, unload it
first (`sudo xmutil unloadapp`).

### 4.2 What the bitstream can't carry

A bitstream configures the PL only. Two settings this design needs live in **PS registers**,
which the bitstream can't touch:

| Setting | Register | Boot firmware leaves | Design needs | Who sets it |
|---|---|---|---|---|
| PL clock `pl_clk0` | CRL_APB `PL0_REF_CTRL` (dividers from IOPLL) | 1500 MHz / 15 / 1 = **100 MHz** | 100 MHz | Nobody needs to: the firmware value is right. `pl_clock.py` checks it |
| Width of `M_AXI_HPM0_FPD` | FPD_SLCR `AFI_FS` bits [9:8] (0/1/2 = 32/64/128) | **32-bit** (`0x0`) | 128-bit | `ps_port_width.py` writes `0x200` and reads it back |

`load_bitstream.sh` runs both scripts after the load. Each one reports what it found and
what it did, including when it did nothing.

**Why the port width matters so much.** The PS presents a 128-bit bus to the PL either way,
but at the 32-bit setting it only drives the first 32-bit lane of each 128-bit word. A
register write to an address in a different lane is lost. In the DMA, `MM2S_DMACR` (0x00)
and `S2MM_DMACR` (0x30) sit in lane 0, so reset and start work. `MM2S_SA` (0x18) and
`MM2S_LENGTH` (0x28) don't, so the DMA never receives a transfer. The result is a timeout with
`DMASR=0`: no error bits, not halted, nothing to go on. `uio_dma_test.py` therefore checks
`AFI_FS` before anything else and refuses to run if it's wrong.

**What PYNQ does instead.** `Overlay()` sets the PL clock from the `.hwh`'s divisors (10 × 1),
which were computed for a 1000 MHz IOPLL. On this firmware that gives **150 MHz**, too fast
for a design timed at 100 MHz. The port width comes from PYNQ's base device-tree overlay
(`pynq.dtbo`, its `afi0` node), which is inserted some time after boot. Step 06 relies on
neither.

## 5. Stage 3: a register window for user space (`uio_overlay.sh apply`)

User space can't address `0xA0000000` directly; it needs a device file to `mmap`. Two
options exist:

- **`/dev/mem`**: maps any physical address. It works, but it's root-only, completely
  unchecked, and nothing in the system says what lives there.
- **UIO** (Userspace I/O): a device-tree node declares the region, and the kernel's generic
  UIO driver exposes exactly that region as `/dev/uioN`. This is the preferred route.

`dma_uio.dtso` is a device-tree overlay with one node:

```dts
step06-dma@a0000000 {
    compatible = "generic-uio";
    reg = <0x0 0xa0000000 0x0 0x10000>;     /* 64-bit address, 64-bit size: 64 KB */
};
```

`uio_overlay.sh apply` compiles it with `dtc` and applies it at runtime through configfs:

```
mkdir /sys/kernel/config/device-tree/overlays/step06_uio
cat dma_uio.dtbo > /sys/kernel/config/device-tree/overlays/step06_uio/dtbo
```

The Kria kernel's command line carries `uio_pdrv_genirq.of_id=generic-uio`, so the
`uio_pdrv_genirq` driver binds any node with that `compatible` string. A new `/dev/uioN`
appears, and `/sys/class/uio/uioN/maps/map0/addr` reads `0xa0000000`. `dtc` prints warnings
about `reg` cells while compiling; they're harmless, because it can't see the target node's
cell sizes until the overlay is applied.

The driver doesn't trust the `N`: it scans `/sys/class/uio/` for the device whose `map0`
starts at `0xA0000000`. If there is none, it falls back to `/dev/mem` and says so. If PYNQ's
base overlay is loaded, its `fabric` node at the same address is found first, which is
equally fine.

## 6. Stage 4: driving one layer (`uio_dma_test.py`)

### 6.1 Setup, once per run

1. **Check the PS port width** (`AFI_FS`, read-only through `/dev/mem`). Stop if it isn't
   128-bit.
2. **Map the registers.** `mmap` the 64 KB window from `/dev/uioN`, and wrap it in a numpy
   `uint32` view. Each register read or write is then exactly one aligned 32-bit load or
   store. Slicing the `mmap` object directly copies bytes and can issue narrower accesses,
   which an AXI4-Lite slave doesn't have to accept.
3. **Map the three buffers** from `/dev/udmabufN` (`O_SYNC`), and read their physical
   addresses and sizes from sysfs.
4. **Reset and start the DMA.** Write `MM2S_DMACR.Reset`; it resets both channels and clears
   itself when done. If it doesn't clear within 1 s, the PL clock isn't running or the
   bitstream isn't loaded. Then set `RS` (run/stop) in both `DMACR`s and check that neither
   `DMASR` still says `Halted`.

### 6.2 The DMA registers used (AXI DMA simple mode, PG021)

| Offset | Register | Use |
|---|---|---|
| 0x00 | `MM2S_DMACR` | bit 0 `RS` run/stop, bit 2 `Reset` (resets both channels) |
| 0x04 | `MM2S_DMASR` | bit 0 `Halted`, bit 1 `Idle`, bits 6:4 errors, bit 12 `IOC` (write 1 to clear) |
| 0x18 / 0x1C | `MM2S_SA` / `_MSB` | physical source address, low and high 32 bits |
| 0x28 | `MM2S_LENGTH` | bytes to send. **Writing it starts the transfer** |
| 0x30 | `S2MM_DMACR` | `RS` |
| 0x34 | `S2MM_DMASR` | as MM2S |
| 0x48 / 0x4C | `S2MM_DA` / `_MSB` | physical destination address |
| 0x58 | `S2MM_LENGTH` | buffer size in bytes; starts the channel. Afterwards it holds the bytes actually received |

`LENGTH` is 26 bits wide in this design (`c_sg_length_width = 26`), so one transfer can be up
to 64 MB − 1. The largest test packet is 16 KB.

### 6.3 One layer, y = W·x

The CPU first writes the operands into the buffers, as little-endian int16:

- `x` (length N), zero-padded up to a multiple of 8, into `udmabuf0`. Eight int16 values
  fill one 128-bit beat, and the kernel counts beats.
- `W` (M rows × N), each row padded the same way, row after row, into `udmabuf1`.

Then the register sequence, timed as one call:

```
S2MM_DA  = phys(udmabuf2);  S2MM_LENGTH = 4*M        # 1. arm the receive side first
MM2S_SA  = phys(udmabuf0);  MM2S_LENGTH = 2*Npad     # 2. packet 1: the vector
poll MM2S_DMASR until Idle; clear IOC
MM2S_SA  = phys(udmabuf1);  MM2S_LENGTH = 2*M*Npad   # 3. packet 2: all weight rows
poll MM2S_DMASR until Idle; clear IOC
poll S2MM_DMASR until Idle; clear IOC                # 4. results are in udmabuf2
check S2MM_LENGTH == 4*M                             #    bytes actually written, up to TLAST
read M int32 results from udmabuf2
```

- **Why arm S2MM first.** Until S2MM has a destination, it holds the result stream's
  `TREADY` low. The kernel then stalls, which back-pressures the weight stream, so MM2S
  never finishes step 3. Since the driver waits for MM2S before going on, arming S2MM later
  would deadlock as soon as the results exceed the small buffering in the path. Armed first,
  it simply waits.
- **Why the vector is a separate transfer.** Its `TLAST` is what tells the kernel the row
  length N, and it switches the kernel from loading x to computing. Each MM2S transfer ends
  with one `TLAST`, so the two packets are two transfers.
- **Polling, not interrupts.** Every wait is a loop on `DMASR`: any of bits 6:4 aborts with
  the register value, and so does a 1 s timeout. The `fabric` node in PYNQ's overlay does
  carry a PL interrupt, so an interrupt-driven version is possible later.
- **Reading `S2MM_LENGTH` back.** In simple mode it holds the number of bytes written before
  `TLAST`. A mismatch means the kernel emitted a different number of rows than expected.
  PYNQ never shows you this number.

Each result is the low 32 bits of the exact dot product: the kernel accumulates in 48 bits
and emits bits [31:0]. The reference model reproduces that truncation (`spec/step05` §4).

### 6.4 What the test does around it

The same eleven cases, seed and order as step 05 (`20260819`), so the operands are
identical: minimal, unaligned N, truncating, three reloads without reset, and the maximum
vector N = 4096. It prints `PASS <case>` with the per-call time, then `Step 06 PASS`. Measured:
0.07–0.10 ms per layer, against ~0.55 ms through PYNQ, and about the same at 150 MHz as at
100 MHz. Almost all of that time is Python and polling, not hardware.

## 7. What replaced what

| PYNQ | Step 06 |
|---|---|
| `Overlay('x.bit')`: load the PL | `.bit.bin` written to `fpga_manager` (`load_bitstream.sh`) |
| `Overlay()`: set PL clocks from `.hwh` | nothing: the firmware's 100 MHz is right. `pl_clock.py` checks it |
| `pynq.dtbo` `afi0`: PS port widths | `ps_port_width.py` |
| `pynq.dtbo` `fabric`, `MMIO`: registers | `dma_uio.dtso` → `/dev/uioN` → `mmap` + numpy `uint32` |
| `allocate()`: DMA buffers | u-dma-buf → `/dev/udmabufN` + `phys_addr` |
| `flush()` / `invalidate()` | uncached mapping (`O_SYNC`) |
| `dma.sendchannel.transfer()` / `wait()` | `SA` / `LENGTH` writes, polling `DMASR` |
| PYNQ venv, `run_pynq.sh`, XRT | system `python3` + numpy, as root |

## 8. When it goes wrong

| Symptom | Cause | Where it's caught |
|---|---|---|
| `M_AXI_HPM0_FPD is not 128-bit` | Bitstream loaded without `ps_port_width.py` | Test refuses to start |
| `DMA MM2S timeout, DMASR=0x00000000` | Port width wrong, check bypassed | Would otherwise be silent |
| `DMA reset did not complete` | PL clock gated, or no bitstream loaded | DMA setup |
| `udmabuf0 missing: load the module first` | Rebooted since `setup_udmabuf.sh` | Buffer setup |
| `... is above 2 GB: the DMA cannot reach it` | CMA placed high (hasn't happened here) | Buffer setup |
| `Registers: no UIO node ... falling back to /dev/mem` | Overlay not applied. Works, just less tidy | Informational |
| `VERDICT: WRONG` from `pl_clock.py` | Clock not 100 MHz, e.g. after a PYNQ load (150 MHz) | `load_bitstream.sh` |
| Board hangs on the first register access | No PL design at `0xA0000000` | Not caught: load first |

## 9. The commands

On the dev machine, once per bitstream:

```bash
make bin_step06
scp build/step05_linear_layer/linear_layer_accel.bit.bin sw/step06_uio_dma/* erik@<board-ip>:~/step06/
```

On the board, after every boot:

```bash
cd ~/step06
sudo xmutil unloadapp            # only if an app is active (sudo xmutil listapps)
./setup_udmabuf.sh               # stage 1: buffers
./load_bitstream.sh              # stage 2: PL + port width + clock check
./uio_overlay.sh apply           # stage 3: /dev/uioN
sudo python3 uio_dma_test.py     # stage 4: Step 06 PASS
```
