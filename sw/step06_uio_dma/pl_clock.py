"""
Report the PL0 clock (pl_clk0) as the PS clock controller has it set.

The step 05 design expects 100 MHz from IOPLL. PYNQ writes the .hwh's
divisors (10 x 1, computed for a 1000 MHz IOPLL) without checking the
real IOPLL; boot firmware v1.05 runs IOPLL at 1500 MHz, so after a PYNQ
load pl_clk0 is 150 MHz. fpga_manager doesn't touch the clock, so after
stage B this shows what the boot firmware left (15 x 1 = 100 MHz).
The kernel's clk_summary caches the boot-time rate and misses PYNQ's
direct register write -- trust this script, not clk_summary. Read-only.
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
print(f"IOPLL_CTRL=0x{io:08X}: fbdiv={fbdiv} div2={int(bool(io & (1 << 16)))}")
if src == 0 and div0 and div1:
    mhz = iopll / div0 / div1
    print(f"IOPLL ~{iopll:.0f} MHz -> pl_clk0 ~{mhz:.1f} MHz "
          f"({'running' if active else 'GATED'})")
    if not active:
        print("VERDICT: FAIL -- pl_clk0 is gated")
    elif abs(mhz - 100.0) < 1.0:
        print("VERDICT: OK -- 100 MHz, as step 05 was timed for")
    else:
        print(f"VERDICT: WRONG -- step 05 was timed for 100 MHz (WNS +2.0 ns, "
              f"fmax ~125 MHz); for 100 MHz from this IOPLL, div0*div1 = "
              f"{iopll / 100:.0f}")
else:
    print("VERDICT: UNKNOWN -- source is not IOPLL or a divisor is 0")
