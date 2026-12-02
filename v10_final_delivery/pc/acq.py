"""
acq.py -- Milestone 5 PC-side acquisition on the CTTC recording.

Does three things the delivered 01_acquire.py does not:
  1. searches a wider Doppler range (the USRP's LO is not a TCXO, so a common offset
     of several kHz is plausible),
  2. repeats the search ~20 s later and turns the code-phase movement into a per-satellite
     'code-rate offset' K.  Tracking needs K because the code NCO is carrier-aided: with an
     LO/sample-clock error the aided code rate is wrong by up to ~2 chips/s, which a 1 Hz DLL
     cannot absorb.  K is the part of the code rate NOT explained by the measured carrier Doppler.
  3. fits the sign of the Doppler->code-rate slope across satellites, which tells whether
     the front end is spectrum-inverted (slope must be +1/F_L1; -1/F_L1 means conjugate the data).

Usage: python acq.py IQ_BIN OUT_JSON [--conj] [--t2 20]
"""
import sys, json, argparse
import numpy as np
from gpslib import *

ap = argparse.ArgumentParser()
ap.add_argument("iq"); ap.add_argument("out")
ap.add_argument("--conj", action="store_true")
ap.add_argument("--t2", type=float, default=20.0, help="second acquisition time, s")
ap.add_argument("--nms", type=int, default=10)
ap.add_argument("--thresh", type=float, default=10.0)
args = ap.parse_args()

def search(iq, prn, dopplers):
    n_ms = len(iq) // N_1MS
    x = iq[: n_ms*N_1MS]
    t = np.arange(n_ms*N_1MS) / FS
    C = np.conj(np.fft.fft(code_1ms(prn))).astype(np.complex64)
    best = (0.0, 0.0, 0, None)
    for fd in dopplers:
        w = np.exp(-2j*np.pi*fd*t).astype(np.complex64)
        X = np.fft.fft((x*w).reshape(n_ms, N_1MS), axis=1)
        P = (np.abs(np.fft.ifft(X*C, axis=1))**2).sum(axis=0)
        k = int(P.argmax())
        if P[k] > best[0]:
            best = (float(P[k]), fd, k, P)
    pk, fd, k, P = best
    metric = pk / float(P.mean())
    a, b, c = P[(k-1) % N_1MS], P[k], P[(k+1) % N_1MS]
    d = 0.5*(a-c)/(a-2*b+c) if (a-2*b+c) != 0 else 0.0
    return metric, fd, k + d

def refine_doppler(iq, prn, fd0, kpos):
    """Residual Doppler from the phase advance of consecutive 1 ms prompts (squared to remove bit flips)."""
    n_ms = len(iq) // N_1MS
    t = np.arange(n_ms*N_1MS) / FS
    x = (iq[: n_ms*N_1MS] * np.exp(-2j*np.pi*fd0*t)).reshape(n_ms, N_1MS)
    ref = np.roll(code_1ms(prn), int(round(kpos)))
    p = (x * ref).sum(axis=1)
    z = p[1:] * np.conj(p[:-1])
    return fd0 + np.angle((z**2).sum())/2.0/(2*np.pi*1e-3), float(np.abs(p).mean())

def acquire_all(start_ms, dopplers_for, label):
    iq = load_ms(args.iq, start_ms, 40, conj=args.conj)       # 40 ms: 10 for search, all for refine
    res = {}
    for prn in range(1, 33):
        m, fd, k = search(iq[: args.nms*N_1MS], prn, dopplers_for(prn))
        if m >= args.thresh:
            fd2, pm = refine_doppler(iq, prn, fd, k)
            res[prn] = dict(prn=int(prn), metric=round(float(m), 2), doppler_hz=round(float(fd2), 1), code_samples=round(float(k), 3))
            print(f"[{label}] PRN {prn:2d} metric {m:5.2f} fd {fd2:+8.1f} Hz  code {k:9.3f} samp", flush=True)
    return res

wide = np.arange(-14000, 14001, 250.0)
a1 = acquire_all(0, lambda p: wide, "t1")
t2_ms = int(args.t2*1000)
a2 = acquire_all(t2_ms, lambda p: (a1[p]["doppler_hz"] + np.arange(-1000, 1001, 100.0)) if p in a1 else [0.0], "t2") if a1 else {}
a2 = {p: v for p, v in a2.items() if p in a1}

# code-rate offset per satellite
dt_periods = (t2_ms) * 1.0              # number of 1 ms periods between the two acquisitions (nominal)
rows = []
for p in sorted(a2):
    dk = a2[p]["code_samples"] - a1[p]["code_samples"]
    dk = (dk + N_1MS/2) % N_1MS - N_1MS/2          # unwrap into (-2000, 2000]
    delta = -dk / (N_1MS * dt_periods)               # fractional code-rate error  (f_code/F_CODE - 1)
    fd_mean = 0.5*(a1[p]["doppler_hz"] + a2[p]["doppler_hz"])
    rows.append((p, fd_mean, delta))
    print(f"PRN {p:2d}: fd_mean {fd_mean:+8.1f} Hz   measured code-rate error {delta*1e6:+8.4f} ppm")

out = dict(iq=args.iq, conj=args.conj, t1_s=0.0, t2_s=args.t2, sats=[])
if len(rows) >= 3:
    fd = np.array([r[1] for r in rows]); dl = np.array([r[2] for r in rows])
    A = np.vstack([fd, np.ones_like(fd)]).T
    (slope, K0), *_ = np.linalg.lstsq(A, dl, rcond=None)
    print(f"\nfit  delta = slope*fd + K :  slope = {slope*F_L1:+.4f} / F_L1   (expect +1 if front end is not inverted)   K = {K0*1e6:+.4f} ppm")
    out["slope_x_FL1"] = float(slope*F_L1); out["K_ppm"] = float(K0*1e6)
    out["residual_ppm"] = [float(v*1e6) for v in (dl - A@np.array([slope, K0]))]
    # K as used by the tracker: part of the code-rate error not explained by +fd/F_L1
    Ks = [d - f/F_L1 for _, f, d in rows]
    out["K_tracker_ppm"] = float(np.median(Ks)*1e6)
    print(f"tracker code-rate offset K (median of delta - fd/F_L1) = {np.median(Ks)*1e6:+.4f} ppm  spread {np.std(Ks)*1e6:.4f} ppm")
for p in sorted(a1):
    s = dict(a1[p]); s["prn"] = p
    s["code_phase_chips"] = round(s["code_samples"] * CPS, 4)
    out["sats"].append(s)
out["sats"].sort(key=lambda s: -s["metric"])
json.dump(out, open(args.out, "w"), indent=2)
print("saved", args.out, " detected:", [s["prn"] for s in out["sats"]])
