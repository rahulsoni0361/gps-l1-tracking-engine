"""
03_verify.py -- Milestone 1 verification on the CTTC recording.

Compares the M1 tracker history (results/<run>/tracking_history.npz, from 02_track.py) epoch by epoch
with an independent reference: the project's reference tracker (pc/track.py) run on the same
recording, which writes track_prnNN.npz into REF_DIR. The two codes are separate implementations
(different window model, code NCO, correlator scaling and seeds); they share only the loop equations.

The two trackers start from different Doppler seeds (M1: 5 ms / 50 Hz fine search; reference:
long-integration acquisition), so the first few hundred epochs are a pull-in transient that is not
expected to match. The verdict therefore uses the second half of the run.

Pass rule per PRN:
  * lock:     I^2/Q^2 over the last 100 epochs > 4        (about 1 means no phase lock)
  * Doppler:  max |fd_M1 - fd_ref| over the second half of the run <= 20 Hz
Also reported: seed error, settle epoch (|dfd| <= 5 Hz from then on), steady-state rms.

Usage: python 03_verify.py RUN_DIR REF_DIR
"""
import sys, os, json, numpy as np

if len(sys.argv) < 3:
    sys.exit(__doc__)
run, ref_dir = sys.argv[1], sys.argv[2]
h = np.load(os.path.join(run, "tracking_history.npz"))
prns = sorted({int(k[3:5]) for k in h.files})
rows, ok_all = [], True
print(f"{'PRN':>4} {'epochs':>7} {'I2/Q2':>7} {'seed dfd':>9} {'settle ep':>9} "
      f"{'2nd-half max|dfd|':>17} {'rms':>6} {'fd_final':>10}  verdict")
for p in prns:
    cf, Ip, Qp = h[f"prn{p:02d}_cf"], h[f"prn{p:02d}_Ip"], h[f"prn{p:02d}_Qp"]
    n = cf.size
    i2q2 = float((Ip[-100:]**2).mean() / max((Qp[-100:]**2).mean(), 1e-12))
    d = cf - np.load(os.path.join(ref_dir, f"track_prn{p:02d}.npz"))["fd"][:n]
    big = np.nonzero(np.abs(d) > 5)[0]
    settle = int(big[-1]) + 1 if big.size else 0
    half = d[n // 2:]
    dmax, drms = float(np.abs(half).max()), float(half.std())
    ok = i2q2 > 4 and dmax <= 20
    ok_all &= ok
    rows.append(dict(prn=p, epochs=int(n), i2q2=round(i2q2, 2), seed_dfd_hz=round(float(d[0]), 2),
                     settle_epoch=settle, half2_max_dfd_hz=round(dmax, 3), half2_rms_hz=round(drms, 3),
                     fd_final_hz=round(float(cf[-1]), 2), passed=bool(ok)))
    print(f"{p:4d} {n:7d} {i2q2:7.2f} {d[0]:+9.1f} {settle:9d} {dmax:17.3f} {drms:6.3f} {cf[-1]:+10.2f}  "
          f"{'PASS' if ok else 'FAIL'}")
print("OVERALL:", "PASS" if ok_all else "FAIL")
json.dump(dict(run=os.path.basename(os.path.normpath(run)), reference=os.path.abspath(ref_dir),
               rule="I2/Q2(last 100) > 4 and max|dfd| over 2nd half of run <= 20 Hz",
               sats=rows, overall=bool(ok_all)),
          open(os.path.join(run, "verify.json"), "w"), indent=2)
