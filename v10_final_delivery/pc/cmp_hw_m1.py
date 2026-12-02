"""
cmp_hw_m1.py HW_DIR M1_HISTORY_NPZ [--out JSON] -- hardware telemetry vs the v10 Milestone-1 Python model.

HW_DIR holds track_prnNN.npz from pc_scripts/m4_client.py (PYNQ-Z2 PL, any stack).
M1_HISTORY_NPZ is m1_python/results/run_20s/tracking_history.npz (02_track.py, v10).
Only PRNs present in both are compared, over the epochs both cover.

The two start from different seeds (hardware: long-integration acquisition; M1: its own 5 ms fine
search), so -- exactly as in m1_python/03_verify.py -- the verdict uses the second half of the
common span. Same thresholds as M1:
  lock     I^2/Q^2 of the HARDWARE prompt, last 100 epochs > 4
  Doppler  max |fd_hw - fd_M1| over the second half <= 20 Hz
"""
import sys, os, glob, json, argparse, numpy as np
ap = argparse.ArgumentParser(); ap.add_argument("hw"); ap.add_argument("m1"); ap.add_argument("--out")
a = ap.parse_args()
m1 = np.load(a.m1)
rows, ok_all = [], True
print(f"{'PRN':>4} {'epochs':>7} {'hw I2/Q2':>9} {'2nd-half mean dfd':>18} {'max|dfd|':>9} {'rms':>6}  verdict")
for f in sorted(glob.glob(os.path.join(a.hw, "track_prn*.npz"))):
    h = np.load(f); p = int(h["prn"])
    key = f"prn{p:02d}_cf"
    if key not in m1.files:
        continue
    n = min(h["fd"].size, m1[key].size)
    d = h["fd"][:n] - m1[key][:n]
    half = d[n // 2:]
    Ip, Qp = h["Ip"][:n], h["Qp"][:n]
    i2q2 = float((Ip[-100:]**2).mean() / max((Qp[-100:]**2).mean(), 1e-12))
    ok = i2q2 > 4 and np.abs(half).max() <= 20
    ok_all &= bool(ok)
    rows.append(dict(prn=p, epochs=int(n), hw_i2q2=round(i2q2, 2), half2_mean_dfd_hz=round(float(half.mean()), 3),
                     half2_max_dfd_hz=round(float(np.abs(half).max()), 3), half2_rms_hz=round(float(half.std()), 3),
                     passed=bool(ok)))
    print(f"{p:4d} {n:7d} {i2q2:9.2f} {half.mean():+18.3f} {np.abs(half).max():9.3f} {half.std():6.3f}  {'PASS' if ok else 'FAIL'}")
print("OVERALL:", "PASS" if ok_all and rows else "FAIL")
if a.out:
    json.dump(dict(hw=os.path.abspath(a.hw), m1=os.path.abspath(a.m1),
                   rule="hw I2/Q2(last 100) > 4 and max|fd_hw - fd_M1| over 2nd half <= 20 Hz",
                   sats=rows, overall=bool(ok_all and rows)), open(a.out, "w"), indent=2)
