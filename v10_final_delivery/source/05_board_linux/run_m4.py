"""
run_m4.py -- board-side broker for ps_server_m4 (Milestone 4/5, PYNQ Linux path).

Loads the frozen overlay, allocates one un-cached 1 MB DMA buffer, then execs the C server with the
buffer's physical address. Same job as run_all_stage3b.py, but for the 'GPSM' v2 wire protocol.
Keep this process alive: if the Overlay/buffer object is garbage-collected the CMA region is freed
under the running server.

Run as root, in a login shell with the PYNQ environment (pynq-venv python3, unbuffered).
"""
import subprocess, sys
import pynq

BIT = "/home/xilinx/gps_m4/tracker_hw.bit"

print("[m4] loading overlay", BIT, flush=True)
ol = pynq.Overlay(BIT)
buf = pynq.allocate(shape=(1 << 20,), dtype="i1", cacheable=False)
phys = hex(buf.device_address)
print("[m4] DMA buffer (1 MB, uncached) at", phys, flush=True)

try:
    rc = subprocess.run(["/home/xilinx/gps_m4/ps_server_m4", phys]).returncode
    print("[m4] ps_server_m4 exited", rc, flush=True)
    sys.exit(rc)
except KeyboardInterrupt:
    print("[m4] interrupted", flush=True)
