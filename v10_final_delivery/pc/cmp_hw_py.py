"""
cmp_hw_py.py -- compare hardware telemetry (m4_client.py output) with the Python reference tracker
(track.py output) epoch by epoch, per PRN.

  python cmp_hw_py.py HW_DIR PY_DIR [--tol-fd 20] [--out summary.json]

Metrics (all computed on the epochs both runs share):
  |P| first1000 / last1000      prompt magnitude, hw vs py   (lock indicator; noise floor ~0.04)
  dfd mean / max (epochs>=500)  hw fd - py fd in Hz
  first_div_ep                  first epoch >= 50 where |dfd| > tol-fd (project's regression metric)
  dcp max (chips)               hw code phase - py code phase, wrapped to +-511.5 chips
Verdict per PRN: PASS when |P| last1000 > 0.15 and max |dfd| (epochs >= 500) <= tol-fd.
"""
import sys, os, json, argparse
import numpy as np

ap = argparse.ArgumentParser()
ap.add_argument("hw"); ap.add_argument("py")
ap.add_argument("--tol-fd", type=float, default=20.0)
ap.add_argument("--out", default=None)
a = ap.parse_args()

rows, summary = [], {}
for fn in sorted(os.listdir(a.hw)):
    if not fn.startswith("track_prn") or not fn.endswith(".npz"):
        continue
    pf = os.path.join(a.py, fn)
    if not os.path.exists(pf):
        print("no python reference for", fn); continue
    h, p = np.load(os.path.join(a.hw, fn)), np.load(pf)
    n = min(len(h["fd"]), len(p["fd"]))
    prn = int(h["prn"])
    hm = np.hypot(h["Ip"][:n], h["Qp"][:n]); pm = np.hypot(p["Ip"][:n], p["Qp"][:n])
    dfd = h["fd"][:n] - p["fd"][:n]
    dcp = (h["cp"][:n] - p["cp"][:n] + 511.5) % 1023.0 - 511.5
    lo = min(500, n - 1)
    big = np.nonzero(np.abs(dfd[50:]) > a.tol_fd)[0]
    first_div = int(big[0] + 50) if big.size else None
    k = min(1000, n)
    r = dict(prn=prn, epochs=n,
             P_hw_first=float(hm[:k].mean()), P_hw_last=float(hm[-k:].mean()),
             P_py_first=float(pm[:k].mean()), P_py_last=float(pm[-k:].mean()),
             dfd_mean=float(dfd[lo:].mean()), dfd_absmax=float(np.abs(dfd[lo:]).max()),
             dfd_final=float(dfd[-1]), first_div_ep=first_div,
             dcp_absmax=float(np.abs(dcp).max()), fd_hw_final=float(h["fd"][n-1]), fd_py_final=float(p["fd"][n-1]))
    r["verdict"] = "PASS" if (r["P_hw_last"] > 0.15 and r["dfd_absmax"] <= a.tol_fd) else "FAIL"
    summary[prn] = r
    print(f"PRN {prn:2d} n={n:6d} |P| hw {r['P_hw_first']:.3f}/{r['P_hw_last']:.3f} py {r['P_py_first']:.3f}/{r['P_py_last']:.3f}"
          f"  dfd mean {r['dfd_mean']:+7.2f} absmax {r['dfd_absmax']:7.2f} final {r['dfd_final']:+7.2f}"
          f"  first_div {first_div}  dcp_max {r['dcp_absmax']:.3f}  {r['verdict']}")
if a.out:
    json.dump(summary, open(a.out, "w"), indent=2)
    print("saved", a.out)
