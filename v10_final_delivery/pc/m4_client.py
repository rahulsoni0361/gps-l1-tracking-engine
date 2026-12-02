"""
m4_client.py -- Milestone 4 PC client:  PC -> board -> PC.

The PC reads the recording, runs nothing itself; it sends the acquisition result and then one
4 x 1 ms window set per epoch, and receives the board's tracking telemetry for every epoch.
Output per satellite is a track_prnXX.npz in the SAME format track.py writes, so nav.py / pvt.py
run unchanged on hardware results.

Wire format: see the header of ps_server_m4.c.

Usage: python m4_client.py IQ_BIN ACQ_JSON OUT_DIR --host 192.168.1.155 --prns 1,23,32,17 [--epochs N]
"""
import socket, struct, json, argparse, time, os
import numpy as np
from gpslib import *

TLM = np.dtype([("ep", "<u4"), ("c0", "<u4"), ("fd", "<f8"), ("cp", "<f8"), ("v", "<f4", 6)])
assert TLM.itemsize == 48

def recv_exact(s, n):
    buf = bytearray()
    while len(buf) < n:
        c = s.recv(n - len(buf))
        if not c:
            raise EOFError("board closed the connection")
        buf += c
    return bytes(buf)

ap = argparse.ArgumentParser()
ap.add_argument("iq"); ap.add_argument("acq"); ap.add_argument("out")
ap.add_argument("--host", default="192.168.1.155"); ap.add_argument("--port", type=int, default=8080)
ap.add_argument("--prns", required=True, help="up to 4 PRNs; if fewer, the first is repeated to fill the channels")
ap.add_argument("--epochs", type=int, default=99999)
ap.add_argument("--negq", default="auto", choices=["auto", "0", "1"],
                help="negate Q before sending. The PL treats raw bytes as the CONJUGATE of I+jQ (that is the I-jQ\n"
                     "convention the 4 MHz Pocket SDR file needs, acq conj=true). A recording acquired with I+jQ\n"
                     "(acq conj=false, e.g. CTTC) therefore needs Q negated. auto = negate iff acq json says conj=false.")
a = ap.parse_args()
os.makedirs(a.out, exist_ok=True)

acq_json = json.load(open(a.acq))
acq = {s["prn"]: s for s in acq_json["sats"]}
negq = (a.negq == "1") or (a.negq == "auto" and acq_json.get("conj", True) is False)
print("negate Q before sending:", negq, flush=True)
prns = [int(p) for p in a.prns.split(",")]
chan_prns = (prns + [prns[0]] * 4)[:4]
sat = []
for p in chan_prns:
    k = acq[p]["code_samples"]
    sat.append(dict(prn=p, off=int(k) % N_1MS, frac=k - int(k), fd0=float(acq[p]["doppler_hz"]),
                    cp0=float((-(k - int(k)) * CPS) % N_CHIPS)))

mm = np.memmap(a.iq, dtype=np.int8, mode="r")
need = max(s["off"] for s in sat) + (a.epochs + 1) * N_1MS
assert mm.size >= 2 * need, "recording too short for requested epochs"

print(f"connecting to {a.host}:{a.port}", flush=True)
s = socket.create_connection((a.host, a.port), timeout=60)
s.setsockopt(socket.IPPROTO_TCP, socket.TCP_NODELAY, 1)
s.sendall(b"GPSM" + struct.pack("<III", 2, 4, a.epochs))
for c in sat:
    s.sendall(struct.pack("<iidd", c["prn"], 0, c["fd0"], c["cp0"]))
    print(f"  PRN {c['prn']:2d}  off {c['off']:4d}  fd0 {c['fd0']:+9.1f}  cp0 {c['cp0']:9.4f}", flush=True)

rec = [np.zeros(a.epochs, TLM) for _ in range(4)]
t0 = time.time()
for ep in range(a.epochs):
    parts = []
    for c in sat:
        st = 2 * (c["off"] + ep * N_1MS)
        w = mm[st: st + 2 * N_1MS]
        if negq:
            w = w.copy(); w[1::2] = -w[1::2]      # int8 negate; recordings here are small-RMS so -128 never occurs
        parts.append(w.tobytes())
    s.sendall(b"".join(parts))
    d = np.frombuffer(recv_exact(s, 4 * 48), dtype=TLM)
    for i in range(4):
        rec[i][ep] = d[i]
    if ep % 5000 == 0:
        print(f"  epoch {ep:6d}  " + "  ".join(f"PRN{sat[i]['prn']}:{rec[i][ep]['fd']:+9.1f}Hz |P|={np.hypot(rec[i][ep]['v'][0], rec[i][ep]['v'][1]):.3f}" for i in range(4))
              + f"   [{time.time()-t0:.0f}s]", flush=True)
s.close()
print(f"streamed {a.epochs} epochs in {time.time()-t0:.1f} s", flush=True)

saved = set()
for i, c in enumerate(sat):
    if c["prn"] in saved or c["prn"] not in prns:
        continue
    saved.add(c["prn"])
    r = rec[i]
    np.savez(os.path.join(a.out, f"track_prn{c['prn']:02d}.npz"), prn=c["prn"], off=c["off"], frac=c["frac"],
             fd=r["fd"], cp=r["cp"], carrier=r["c0"].astype(np.float64) / 2**32 * 2 * np.pi,
             Ip=r["v"][:, 0].astype(np.float64), Qp=r["v"][:, 1].astype(np.float64),
             Ie=r["v"][:, 2].astype(np.float64), Qe=r["v"][:, 3].astype(np.float64),
             Il=r["v"][:, 4].astype(np.float64), Ql=r["v"][:, 5].astype(np.float64))
    mag = np.hypot(r["v"][:, 0], r["v"][:, 1])
    print(f"PRN {c['prn']:2d}: |P| first1000 {mag[:1000].mean():.3f}  last1000 {mag[-1000:].mean():.3f}  fd_final {r['fd'][-1]:+.2f}", flush=True)
