# How the software stack on the KR260 fits together

What sits between a Python script on the PS and your logic in the PL, and where Linux fits.
Written for someone who knows the hardware side well and uses Linux day to day, but hasn't
needed its internals. Board-specific facts (firmware, SD cards, CMA numbers) live in the
`kriasetup` repo; this doc is the general picture.

## 1. The whole picture

```
  Your Python script
  ─────────────────────────────────────────────────────────────── user space
   PYNQ path (steps 01–05)              Step 06 path (no PYNQ)
   ┌────────────────────────┐           ┌──────────────────────────┐
   │ pynq: Overlay, MMIO,   │           │ numpy + mmap             │
   │       allocate, DMA    │           │ (uio_dma_test.py)        │
   ├────────────────────────┤           └──────────────────────────┘
   │ XRT user library       │
   │ (libxrt, xclbinutil)   │
   └────────────────────────┘
        │                │                   │           │
   /dev/dri/renderD128  /dev/mem        /dev/uio0   /dev/udmabuf0   ← device files
  ─────────────────────────────────────────────────────────────── kernel space
   zocl (XRT driver)              uio_pdrv_genirq     u-dma-buf     ← drivers
   fpga_manager (loads bitstreams)   CMA (contiguous memory pool)
   MMU / page tables          device tree (what hardware exists, where)
  ─────────────────────────────────────────────────────────────── hardware
   A53 cores ── caches ── DDR          AXI (HPM0 → PL, HPC0 → DDR)
                                       PL: AXI DMA + your kernel
```

Read it bottom-up: the hardware exists, the **device tree** tells the kernel about it,
**drivers** in the kernel manage it, they expose **device files**, and user-space programs
(your script, PYNQ, XRT) open those files.

## 2. Linux concepts you need (and only those)

**Kernel space vs user space.** The kernel runs privileged and owns the hardware. Your
program runs unprivileged in user space and can't touch hardware directly: it asks the kernel,
through system calls (`open`, `read`, `write`, `ioctl`, `mmap`). A **driver** is the kernel
code for one kind of device.

**Kernel modules.** Drivers can be built into the kernel or loaded as modules (`.ko` files):
`lsmod` lists loaded modules, `modprobe name` / `insmod file.ko` loads one, `rmmod` unloads.
`zocl` and `u-dma-buf` are modules. A module is built for one exact kernel version, so a kernel
update can need a rebuild (DKMS automates that).

**"Everything is a file."** The kernel exposes devices and state as files:
- `/dev/…` — device nodes you `open()` and use: `/dev/uio0`, `/dev/udmabuf0`, `/dev/mem`.
- `/sys/…` (sysfs) — one small text file per attribute: `/sys/class/u-dma-buf/udmabuf0/phys_addr`,
  `/sys/class/fpga_manager/fpga0/state`. `cat` to read, `echo … >` to write.
- `/proc/…` — process and kernel info: `/proc/meminfo` (CMA numbers), `/proc/cmdline`
  (boot arguments), `/proc/device-tree` (the live device tree).

**Virtual vs physical addresses.** Every process sees its own virtual address space; the
A53's MMU translates to physical addresses using page tables the kernel manages. Hardware
outside the CPU — your AXI DMA — knows nothing about this and uses **physical** addresses.
Two consequences:
- To hand the DMA a buffer, you need the buffer's *physical* address. User space normally
  can't learn it; a driver must tell you (`zocl` does it inside XRT; `u-dma-buf` puts it in
  sysfs).
- A buffer that looks contiguous in virtual memory is usually scattered across physical
  4 KB pages. A simple-mode DMA (no scatter-gather) needs it **physically contiguous**.

**`mmap`.** Maps something into your address space so you access it like an array. Mapping
`/dev/uio0` gives you the DMA's register window; mapping `/dev/udmabuf0` gives you the
buffer. Each read/write in Python then becomes a load/store on the bus — numpy `uint32` views
make each one a single 32-bit access.

**CMA (Contiguous Memory Allocator).** A pool of DDR reserved at boot (`cma=1000M` on the
kernel command line) from which drivers can carve large physically contiguous buffers. Both
`zocl` and `u-dma-buf` allocate from it; so do the display and GPU drivers, which is why GNOME
on 22.04 leaves little free. `grep -i cma /proc/meminfo` shows the numbers.

**Caches and coherency.** The CPU writes through its caches; the DMA reads DDR. Either the
buffer is mapped **uncached** (step 06 opens it `O_SYNC`), or software flushes before the
DMA reads and invalidates after it writes (PYNQ's `flush()` / `invalidate()`, done by
`zocl`). Same problem as any cache in front of a shared memory, solved in software here.

**Root.** `/dev/mem`, `/dev/uio*`, `/dev/udmabuf*` belong to root by default, hence `sudo`.
A udev rule can give them to a group instead.

## 3. From power-on to a running PL

```
QSPI (on the SOM)                SD card (via USB card reader on the KR260)
┌───────────────────────────┐    ┌───────────────────────────────────────────┐
│ boot firmware BOOT.BIN    │    │ system-boot: boot.scr, image.fit           │
│  FSBL  → inits PS, DDR    │    │   (kernel + DTB + initrd)                  │
│  PMU fw, ATF (secure mon.)│ →  │ writable: Ubuntu root file system          │
│  U-Boot → finds SD, loads │    └───────────────────────────────────────────┘
│           kernel + DTB    │
└───────────────────────────┘
        → Linux kernel starts, reads the DTB, binds drivers
        → systemd starts services, you log in
        → (later) a bitstream is loaded into the PL, plus an overlay describing it
```

- The **boot firmware** (FSBL, PMU firmware, ATF, U-Boot) is in QSPI, A/B slots. It's what
  v1.04 / v1.05 / v1.08 refer to.
- **U-Boot** is the bootloader. A `ZynqMP>` prompt means it found nothing to boot.
- The **kernel command line** (`cat /proc/cmdline`) carries settings like `cma=1000M` and
  `uio_pdrv_genirq.of_id=generic-uio` (the latter is what makes step 06's UIO node bind).
- At boot the PL is typically empty or holds a starter-kit design; your bitstream comes later.

## 4. Device tree (DTB) and overlays

On ARM, hardware can't be discovered by probing, so the kernel is *told* what exists by the
**device tree**: CPUs, memory, CMA/reserved regions, every peripheral's register address,
interrupts, clocks, and which driver to bind (by its `compatible` string).

- `.dts` = source, `.dtb` = compiled blob, `dtc` converts between them.
- U-Boot loads the DTB for the SOM + carrier (e.g. `zynqmp-sk-kr260-revB.dtb`) and passes it to
  the kernel. `/proc/device-tree` shows what the running kernel got.
- An **overlay** (`.dtbo`) patches the tree at runtime. That's how hardware in the PL becomes
  visible after a bitstream is loaded. Applied through configfs:
  `/sys/kernel/config/device-tree/overlays/<name>/dtbo`. Examples on this board:
  - PYNQ's `insert_dtbo.py` adds the `zocl` node at every login;
  - step 06's `dma_uio.dtbo` adds a `generic-uio` node for the DMA at `0xA0000000`;
  - `xmutil loadapp` applies an app's overlay together with its bitstream.

Hardware analogy: the device tree is the address map and port map handed to the OS, and the
`compatible` string selects which driver gets instantiated on each node.

## 5. Loading the PL

- **`fpga_manager`** is the kernel framework that programs the PL. Lowest level: copy a
  `.bit.bin` to `/lib/firmware` and write its name to `/sys/class/fpga_manager/fpga0/firmware`
  (step 06's `load_bitstream.sh`). It loads the bitstream only — it doesn't set PL clocks or
  add device-tree nodes.
- **`xmutil` / `dfx-mgr`** (Kria's tools) load an "app": bitstream + overlay + metadata in one go,
  via `fpga_manager`. `xmutil listapps`, `loadapp`, `unloadapp`.
- **PYNQ `Overlay()`** loads via XRT and also sets the PL clocks from the `.hwh`.

## 6. XRT and `zocl`

**XRT (Xilinx Runtime)** is AMD's runtime for FPGA accelerators, PCIe cards and embedded
boards alike:
- user space: `libxrt` (C++ API, Python bindings `pyxrt`) and tools (`xbutil`, `xclbinutil`);
- kernel: **`zocl`** on embedded Zynq/Versal (`xocl` / `xclmgmt` on PCIe cards).

**`zocl`** ("Zynq OpenCL") is the kernel driver underneath. It:
- allocates physically contiguous **buffer objects** from CMA, maps them to user space, and
  handles cache flush/invalidate;
- loads `xclbin` content through `fpga_manager` and starts/stops HLS-style compute units;
- shows up as a DRM device, `/dev/dri/renderD*`.

It only binds to a device-tree node with `compatible = "xlnx,zocl"`, which Kria's Ubuntu DTB
doesn't have — hence PYNQ's overlay. An **`xclbin`** is XRT's container: bitstream plus metadata
about memory banks and compute units. PYNQ wraps your `.bit` into a temporary one.

For a hand-written AXI-Lite block plus an AXI DMA, XRT's compute-unit model adds a layer you
don't need; step 06 skips it.

## 7. PYNQ and Kria-PYNQ

- **PYNQ** is a Python library (`Overlay`, `MMIO`, `allocate`, DMA drivers) on top of XRT.
- On PYNQ's own boards (PYNQ-Z2, ZCU104), PYNQ ships the **whole SD image** — effectively a small
  distribution with everything prebuilt.
- On Kria, the OS is Canonical's Ubuntu, so **Kria-PYNQ** is an add-on installer that retrofits
  the missing pieces: XRT matched to the kernel's `zocl`, the `zocl` device-tree overlay, the
  environment (`XILINX_XRT`, venv), and board files. That glue is tied to one Ubuntu release;
  Kria-PYNQ supports 22.04 only.
- **`run_pynq.sh`** exists because `sudo` drops the login environment those pieces need.

## 8. Same job, two stacks

| Job | PYNQ path | Step 06 path | Kernel piece doing the work |
|---|---|---|---|
| Load bitstream | `Overlay("x.bit")` | `load_bitstream.sh` | `fpga_manager` |
| Set PL clock | `Overlay()` from `.hwh` | open (see spec §4) | PS clock registers |
| Register access | `MMIO` / `ol.axi_dma_0` | `mmap` of `/dev/uio0` (or `/dev/mem`) | `uio_pdrv_genirq` |
| DMA buffer | `allocate()` | `/dev/udmabuf0` + `phys_addr` | `zocl` vs `u-dma-buf`, both from CMA |
| Cache handling | `flush()` / `invalidate()` | uncached mapping (`O_SYNC`) | the buffer driver |
| Start / wait for DMA | `transfer()` / `wait()` | DMACR/DMASR/LENGTH by hand | none (user space polls) |
| Describe the PL to Linux | `zocl` overlay | `dma_uio.dtbo` | device-tree overlays (configfs) |

## 9. Where to look

```sh
uname -r                                   # kernel version
cat /proc/cmdline                          # boot arguments (cma=, uio_pdrv_genirq…)
grep -i cma /proc/meminfo                  # contiguous memory pool
lsmod | grep -e zocl -e uio -e u_dma_buf   # loaded drivers
ls /sys/kernel/config/device-tree/overlays # applied overlays
ls /sys/class/uio/ ; cat /sys/class/uio/uio*/maps/map0/addr
cat /sys/class/fpga_manager/fpga0/state    # PL state ("operating" after a load)
sudo dmesg | tail                          # kernel log: driver messages, errors
dtc -I fs -O dts /proc/device-tree | less  # the live device tree, readable
sudo xmutil listapps ; sudo xmutil bootfw_status
```

## 10. Glossary

| Term | Meaning |
|---|---|
| PS / PL | Processing system (A53 cores, DDR controller) / programmable logic |
| FSBL, PMU fw, ATF | First-stage boot loader; power-management firmware; Arm Trusted Firmware (secure monitor) |
| U-Boot | Bootloader that loads the kernel and DTB |
| DTB / DTS / DTBO | Device tree blob / source / overlay |
| `compatible` | Device-tree string that selects the driver for a node |
| Module (`.ko`) | Loadable kernel driver |
| sysfs, configfs, procfs | Kernel state as files: `/sys`, `/sys/kernel/config`, `/proc` |
| MMU | Translates virtual to physical addresses |
| CMA | Boot-time reserved pool for physically contiguous buffers |
| UIO | Userspace I/O: a generic driver that lets user space `mmap` a register window |
| u-dma-buf | Third-party module giving user space contiguous DMA buffers and their physical address |
| `fpga_manager` | Kernel framework that programs the PL |
| XRT / `zocl` | Xilinx Runtime / its embedded kernel driver |
| `xclbin` | XRT's container: bitstream + metadata |
| DRM | Direct Rendering Manager: the kernel's GPU/display subsystem; `zocl` borrows its buffer model |
| DKMS | Rebuilds out-of-tree modules automatically after kernel updates |
