"""
Step 06, stage A: let PYNQ load the bitstream (and set the PL clock), then exit.

The configured PL and the clock setting outlive this process, so
uio_dma_test.py can then run with no PYNQ at all. Run via ./run_pynq.sh.
"""
from pynq import Overlay

ol = Overlay("linear_layer_accel.bit")
print("Bitstream loaded by PYNQ. IP:", list(ol.ip_dict.keys()))
print("PYNQ exits now; the PL stays configured. Next: sudo python3 uio_dma_test.py")
