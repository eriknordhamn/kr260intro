"""
Report the PL0 clock (pl_clk0) as the PS clock controller has it set.

The step 05 design expects 100 MHz from IOPLL. PYNQ sets this from the
.hwh when it loads an overlay; loading through fpga_manager does not, so
after stage B this shows what the boot firmware left. Read-only.
Run as root: sudo python3 pl_clock.py
"""
import mmap
import os

CRL_APB = 0xFF5E0000
IOPLL_CTRL = 0x020
PL0_REF_CTRL = 0x0C0
PS_REF_MHZ = 33.333            # KR260 PS reference clock
SRC = {0: "IOPLL", 2: "RPLL", 3: "DPLL"}

fd = os.open("/dev/mem", os.O_RDONLY | os.O_SYNC)
mm = mmap.mmap(fd, 0x1000, mmap.MAP_SHARED, mmap.PROT_READ, offset=CRL_APB)
rd = lambda off: int.from_bytes(mm[off:off + 4], "little")

pl0 = rd(PL0_REF_CTRL)
io = rd(IOPLL_CTRL)
src = pl0 & 0x7
div0 = (pl0 >> 8) & 0x3F
div1 = (pl0 >> 16) & 0x3F
active = bool(pl0 & (1 << 24))
fbdiv = (io >> 8) & 0x7F
iopll = PS_REF_MHZ * fbdiv / (2 if io & (1 << 16) else 1)

print(f"PL0_REF_CTRL=0x{pl0:08X}: src={SRC.get(src, src)} div0={div0} div1={div1} "
      f"clkact={int(active)}")
if src == 0 and div0 and div1:
    print(f"IOPLL ~{iopll:.0f} MHz -> pl_clk0 ~{iopll / div0 / div1:.1f} MHz "
          f"({'running' if active else 'GATED'}); step 05 expects 100 MHz")
else:
    print("source is not IOPLL or a divisor is 0: frequency not computed")
