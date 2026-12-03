"""
Step 06: UIO + DMA buffers -- step 05's linear layer driven without PYNQ.

Same bitstream, same packet protocol, same test cases and seed as
sw/step05_linear_layer/linear_layer_test.py, but every PYNQ convenience is
replaced by the kernel interface underneath it:

    PYNQ                         here
    ol.axi_dma_0 (MMIO)          UIO device (/dev/uioN) mapped with mmap,
                                 falling back to /dev/mem if no UIO node exists
    allocate()                   u-dma-buf (/dev/udmabufN): physically
                                 contiguous CMA memory, physical address read
                                 from sysfs
    dma.sendchannel.transfer()   AXI DMA simple-mode registers written directly
                                 (PG021: DMACR / DMASR / SA / DA / LENGTH)
    buffer flush()/invalidate()  none: buffers are opened O_SYNC, i.e. mapped
                                 uncached, so the CPU never holds stale lines

Bitstream loading is NOT done here; see spec/step06_uio_dma.md section 4
(stage A: PYNQ loads it; stage B: fpga_manager, load_bitstream.sh).
Neither is the PS master port width (ps_port_width.py); it is checked here,
because at the wrong width DMA transfers time out with no error bits.

Run as root with the system Python (numpy only, no PYNQ venv needed):
    sudo python3 uio_dma_test.py
"""
import glob
import mmap
import os
import sys
import time

import numpy as np

# --- Hardware facts from the step 05 block design --------------------------
# vivado/step05_linear_layer/linear_layer_accel_bd.tcl, assign_bd_address
DMA_BASE = 0xA0000000
DMA_SPAN = 0x10000
# The DMA's masters reach only HPC0_DDR_LOW, i.e. physical 0 .. 2 GB.
# A buffer above that would be silently unreachable, so it is checked.
DMA_REACH = 0x80000000

LANES = 8            # int16 operands per 128-bit beat
MAX_N = 4096         # vector cache depth in the kernel
MASK32 = 0xFFFFFFFF

# --- AXI DMA simple (direct register) mode, PG021 --------------------------
MM2S_DMACR, MM2S_DMASR = 0x00, 0x04
MM2S_SA, MM2S_SA_MSB, MM2S_LENGTH = 0x18, 0x1C, 0x28
S2MM_DMACR, S2MM_DMASR = 0x30, 0x34
S2MM_DA, S2MM_DA_MSB, S2MM_LENGTH = 0x48, 0x4C, 0x58

CR_RS = 1 << 0        # run/stop
CR_RESET = 1 << 2     # soft reset (resets both channels)
SR_HALTED = 1 << 0
SR_IDLE = 1 << 1
SR_ERRORS = 0x70      # DMAIntErr | DMASlvErr | DMADecErr
SR_IOC = 1 << 12      # write 1 to clear

TIMEOUT_S = 1.0

# --- PS master port width, FPD_SLCR AFI_FS bits [9:8] (2 = 128-bit) ---------
AFI_FS = 0xFD615000


def check_hpm0_width():
    fd = os.open("/dev/mem", os.O_RDONLY | os.O_SYNC)
    m = mmap.mmap(fd, 0x1000, mmap.MAP_SHARED, mmap.PROT_READ, offset=AFI_FS)
    v = int.from_bytes(m[0:4], "little")
    m.close()
    os.close(fd)
    if (v >> 8) & 0x3 != 2:
        sys.exit(f"AFI_FS=0x{v:X}: M_AXI_HPM0_FPD is not 128-bit, so DMA register "
                 "writes would be lost. Run: sudo python3 ps_port_width.py")
    print(f"PS port: AFI_FS=0x{v:X}, M_AXI_HPM0_FPD 128-bit")


# --- Register window: UIO, else /dev/mem -----------------------------------
def find_uio(base):
    """Return (/dev/uioN, size) whose map0 starts at base, or None."""
    for d in sorted(glob.glob("/sys/class/uio/uio*")):
        try:
            addr = int(open(f"{d}/maps/map0/addr").read(), 16)
            size = int(open(f"{d}/maps/map0/size").read(), 16)
        except OSError:
            continue
        if addr == base:
            return "/dev/" + os.path.basename(d), size
    return None


class Regs:
    """32-bit register access to the DMA's AXI4-Lite window.

    Access goes through a numpy uint32 view so each read/write is a single
    aligned 32-bit load/store. Slicing the mmap object itself copies bytes
    and may issue narrower accesses, which AXI4-Lite slaves need not accept.
    """

    def __init__(self):
        found = find_uio(DMA_BASE)
        if found:
            path, size = found
            offset = 0                      # UIO: map N is at offset N*pagesize
            print(f"Registers: UIO {path} (map0 0x{DMA_BASE:08X}, 0x{size:X} bytes)")
        else:
            path, size, offset = "/dev/mem", DMA_SPAN, DMA_BASE
            print("Registers: no UIO node for 0x%08X -> falling back to /dev/mem "
                  "(apply dma_uio.dtbo with uio_overlay.sh to use UIO)" % DMA_BASE)
        fd = os.open(path, os.O_RDWR | os.O_SYNC)
        self.mm = mmap.mmap(fd, size, mmap.MAP_SHARED,
                            mmap.PROT_READ | mmap.PROT_WRITE, offset=offset)
        os.close(fd)
        self.w = np.frombuffer(self.mm, dtype=np.uint32)

    def rd(self, off):
        return int(self.w[off >> 2])

    def wr(self, off, val):
        self.w[off >> 2] = val & 0xFFFFFFFF


# --- DMA buffers: u-dma-buf ------------------------------------------------
class UdmaBuf:
    """A u-dma-buf region: /dev/<name> for data, sysfs for the physical address.

    Opened O_SYNC, which u-dma-buf maps uncached (its default sync_mode), so
    neither a flush before MM2S nor an invalidate after S2MM is needed.
    The price is slow CPU access to the buffer; the cached alternative is
    spec section 6.
    """

    def __init__(self, name):
        sysfs = f"/sys/class/u-dma-buf/{name}"
        if not os.path.isdir(sysfs):
            sys.exit(f"{sysfs} missing: load the module first (setup_udmabuf.sh)")
        self.phys = int(open(f"{sysfs}/phys_addr").read(), 16)
        self.size = int(open(f"{sysfs}/size").read())
        if self.phys + self.size > DMA_REACH:
            sys.exit(f"{name} at 0x{self.phys:X}+0x{self.size:X} is above 2 GB: "
                     "the DMA cannot reach it (HPC0_DDR_LOW only)")
        fd = os.open(f"/dev/{name}", os.O_RDWR | os.O_SYNC)
        self.mm = mmap.mmap(fd, self.size, mmap.MAP_SHARED,
                            mmap.PROT_READ | mmap.PROT_WRITE)
        os.close(fd)
        print(f"Buffer {name}: phys 0x{self.phys:08X}, {self.size} bytes, uncached")

    def view(self, dtype, count):
        nbytes = np.dtype(dtype).itemsize * count
        if nbytes > self.size:
            raise ValueError(f"{nbytes} bytes needed, buffer holds {self.size}")
        return np.frombuffer(self.mm, dtype=dtype, count=count)


# --- DMA control -----------------------------------------------------------
class Dma:
    def __init__(self, regs):
        self.r = regs
        self.r.wr(MM2S_DMACR, CR_RESET)
        t0 = time.monotonic()
        while self.r.rd(MM2S_DMACR) & CR_RESET:
            if time.monotonic() - t0 > TIMEOUT_S:
                sys.exit("DMA reset did not complete: is the bitstream loaded and the PL clock running?")
        self.r.wr(MM2S_DMACR, CR_RS)
        self.r.wr(S2MM_DMACR, CR_RS)
        for name, sr in (("MM2S", MM2S_DMASR), ("S2MM", S2MM_DMASR)):
            v = self.r.rd(sr)
            print(f"DMA {name} after reset+run: DMASR=0x{v:08X}")
            if v & SR_HALTED:
                sys.exit(f"DMA {name} still halted after run/stop=1")

    def _start(self, addr_reg, msb_reg, len_reg, phys, nbytes):
        self.r.wr(addr_reg, phys & 0xFFFFFFFF)
        self.r.wr(msb_reg, phys >> 32)
        self.r.wr(len_reg, nbytes)          # writing LENGTH starts the transfer

    def send(self, buf, nbytes):
        self._start(MM2S_SA, MM2S_SA_MSB, MM2S_LENGTH, buf.phys, nbytes)

    def recv(self, buf, nbytes):
        self._start(S2MM_DA, S2MM_DA_MSB, S2MM_LENGTH, buf.phys, nbytes)

    def wait(self, name):
        sr_off = MM2S_DMASR if name == "MM2S" else S2MM_DMASR
        t0 = time.monotonic()
        while True:
            sr = self.r.rd(sr_off)
            if sr & SR_ERRORS:
                sys.exit(f"DMA {name} error, DMASR=0x{sr:08X}")
            if sr & SR_IDLE:
                break
            if time.monotonic() - t0 > TIMEOUT_S:
                sys.exit(f"DMA {name} timeout, DMASR=0x{sr:08X}")
        self.r.wr(sr_off, SR_IOC)
        if name == "S2MM":
            # In simple mode S2MM_LENGTH now holds the bytes actually written,
            # i.e. where TLAST ended the packet. PYNQ hides this.
            return self.r.rd(S2MM_LENGTH)
        return None


# --- Same numerics as step 05 ----------------------------------------------
OPERAND_LIMIT = 1 << 14
rng = np.random.default_rng(seed=20260819)


def pad_to_lanes(a):
    n = a.shape[-1]
    pad = (-n) % LANES
    if pad == 0:
        return a
    width = [(0, 0)] * (a.ndim - 1) + [(0, pad)]
    return np.pad(a, width, mode="constant")


def reference(x, w_row):
    exact = sum(int(a) * int(b) for a, b in zip(x, w_row))
    return exact & MASK32, exact


def run_layer(dma, bufs, x, w):
    vec_buf, wgt_buf, res_buf = bufs
    m = w.shape[0]
    xp = pad_to_lanes(x)
    wp = pad_to_lanes(w).reshape(-1)
    assert xp.shape[-1] <= MAX_N

    vec_buf.view(np.int16, xp.size)[:] = xp
    wgt_buf.view(np.int16, wp.size)[:] = wp

    t0 = time.perf_counter()
    dma.recv(res_buf, 4 * m)               # arm S2MM before anything is sent
    dma.send(vec_buf, 2 * xp.size)         # packet 1: the vector
    dma.wait("MM2S")
    dma.send(wgt_buf, 2 * wp.size)         # packet 2: all M rows, one TLAST
    dma.wait("MM2S")
    got = dma.wait("S2MM")
    elapsed = time.perf_counter() - t0

    if got != 4 * m:
        print(f"  note: S2MM wrote {got} bytes, expected {4 * m}")
    return [int(v) for v in res_buf.view(np.uint32, m)], elapsed


def main():
    if os.geteuid() != 0:
        sys.exit("run as root: sudo python3 uio_dma_test.py")
    check_hpm0_width()
    dma = Dma(Regs())
    bufs = (UdmaBuf("udmabuf0"), UdmaBuf("udmabuf1"), UdmaBuf("udmabuf2"))

    failures = 0

    def check(name, n, m):
        nonlocal failures
        x = rng.integers(-OPERAND_LIMIT, OPERAND_LIMIT, size=n, dtype=np.int16)
        w = rng.integers(-OPERAND_LIMIT, OPERAND_LIMIT, size=(m, n), dtype=np.int16)
        results, elapsed = run_layer(dma, bufs, x, w)
        bad = sum(1 for r in range(m) if results[r] != reference(x, w[r])[0])
        if bad:
            r = next(r for r in range(m) if results[r] != reference(x, w[r])[0])
            print(f"FAIL {name}: {bad}/{m} rows wrong, first row {r}: "
                  f"got 0x{results[r]:08X} expected 0x{reference(x, w[r])[0]:08X}")
            failures += 1
        else:
            print(f"PASS {name}: N={n} M={m} [{elapsed*1e3:.3f} ms]")

    # Same cases, same order, same seed as step 05: identical inputs.
    check("minimal", LANES, 1)
    check("single-beat rows", LANES, 4)
    check("small", 64, 4)
    check("medium", 256, 8)
    check("unaligned N=100", 100, 3)
    check("unaligned N=1", 1, 2)
    check("truncating", 1024, 4)
    check("reload 1", 32, 2)
    check("reload 2", 512, 2)
    check("reload 3", 128, 6)
    check("max vector", MAX_N, 2)

    if failures:
        sys.exit(f"Step 06 FAIL: {failures} cases")
    print("Step 06 PASS")


if __name__ == "__main__":
    main()
