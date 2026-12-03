"""
Set the PS master port M_AXI_HPM0_FPD to the width the step 05 design uses
(128 bits), and report what it found and did.

The width lives in FPD_SLCR AFI_FS bits [9:8] (0 = 32, 1 = 64, 2 = 128),
which the PL design cannot set itself. The boot firmware leaves it at 32;
something in PYNQ's overlay load sets it, a plain fpga_manager load does
not. At the wrong width, AXI-Lite writes land only on registers in the
first 32-bit lane of each 128-bit word: the DMA's DMACR (0x00, 0x30)
works, SA/DA/LENGTH are lost, and transfers time out with no error bits.
See spec/step06_uio_dma.md section 4.

HPC0 (the DMA's memory port, AFIFM RDCTRL/WRCTRL) already reads 128-bit
from the boot firmware and is only reported, not written.

Run as root: sudo python3 ps_port_width.py [--check]
  --check   report only; exit 1 if HPM0 is not 128-bit
"""
import mmap
import os
import sys

AFI_FS = 0xFD615000           # FPD_SLCR
HPM0_SHIFT, HPM0_MASK = 8, 0x3
HPC0_RDCTRL, HPC0_WRCTRL = 0xFD360000, 0xFD360014
WIDTH = {0: 32, 1: 64, 2: 128}         # AFI_FS encoding
AFIFM_WIDTH = {0: 128, 1: 64, 2: 32}   # AFIFM RDCTRL/WRCTRL bits [1:0]: the reverse
WANT = 2                      # 128-bit

check_only = "--check" in sys.argv[1:]
fd = os.open("/dev/mem", (os.O_RDONLY if check_only else os.O_RDWR) | os.O_SYNC)
prot = mmap.PROT_READ | (0 if check_only else mmap.PROT_WRITE)


def page(addr):
    return mmap.mmap(fd, 0x1000, mmap.MAP_SHARED, prot, offset=addr & ~0xFFF), addr & 0xFFF


def rd(addr):
    m, off = page(addr)
    return int.from_bytes(m[off:off + 4], "little")


def wr(addr, val):
    m, off = page(addr)
    m[off:off + 4] = val.to_bytes(4, "little")


def hpm0(v):
    return (v >> HPM0_SHIFT) & HPM0_MASK


for name, addr in (("RDCTRL", HPC0_RDCTRL), ("WRCTRL", HPC0_WRCTRL)):
    v = rd(addr)
    print(f"HPC0 AFIFM {name}=0x{v:X}: {AFIFM_WIDTH.get(v & 0x3, '?')}-bit (not changed)")

old = rd(AFI_FS)
print(f"AFI_FS=0x{old:X}: M_AXI_HPM0_FPD {WIDTH.get(hpm0(old), '?')}-bit")
if hpm0(old) == WANT:
    print("HPM0 width: already 128-bit, nothing written")
elif check_only:
    sys.exit("HPM0 width: WRONG (want 128-bit). Run: sudo python3 ps_port_width.py")
else:
    new = (old & ~(HPM0_MASK << HPM0_SHIFT)) | (WANT << HPM0_SHIFT)
    wr(AFI_FS, new)
    back = rd(AFI_FS)
    if hpm0(back) != WANT:
        sys.exit(f"HPM0 width: wrote 0x{new:X}, reads back 0x{back:X} -- write BLOCKED")
    print(f"HPM0 width: set to 128-bit (wrote 0x{new:X}, reads back 0x{back:X})")
