"""
pvt.py TRACK_DIR [OUT_CSV] -- pseudoranges from tracked code phase + decoded nav, least-squares PVT at 1 Hz.

Timing chain (all derived from the data, nothing assumed):
  code start in window ep      S(ep)  = N0 + ((-cp) mod 1023) / rate        [receiver samples]
  transmit time of that start  T(j)   = TOW_subframe_start + (j - j_start) * 1 ms   [SV time]
  at receiver sample n_ref     T_sv   = T(j*) + (n_ref - S*)/FS/(1+d)        (j* = nearest code start)
  pseudorange                  rho    = c * (t_ref - (T_sv - dt_sv))         t_ref arbitrary & common
The unknown common offset of t_ref is the receiver clock bias solved with x,y,z.
Atmosphere: simple elevation-dependent tropospheric model; NO ionospheric model (subframe 4 not decoded),
so a residual of a few metres to ~15 m is expected.
"""
import sys, glob, math
import numpy as np
import nav
from gpslib import *

REF_LLA = (41.2749, 1.98754, 100.795)       # GNSS-SDR's own published fix for this recording (not surveyed truth)

def lla_to_ecef(lat, lon, h):
    a, f = 6378137.0, 1/298.257223563
    e2 = f*(2-f); la, lo = math.radians(lat), math.radians(lon)
    N = a/math.sqrt(1 - e2*math.sin(la)**2)
    return np.array([(N+h)*math.cos(la)*math.cos(lo), (N+h)*math.cos(la)*math.sin(lo), (N*(1-e2)+h)*math.sin(la)])

def ecef_to_lla(p):
    a, f = 6378137.0, 1/298.257223563
    e2 = f*(2-f); x, y, z = p
    lon = math.atan2(y, x); r = math.hypot(x, y); lat = math.atan2(z, r*(1-e2))
    for _ in range(8):
        N = a/math.sqrt(1 - e2*math.sin(lat)**2)
        h = r/math.cos(lat) - N
        lat = math.atan2(z, r*(1 - e2*N/(N+h)))
    return math.degrees(lat), math.degrees(lon), h

def enu_err(p, ref):
    lat, lon, _ = ecef_to_lla(ref); la, lo = math.radians(lat), math.radians(lon)
    d = p - ref
    e = -math.sin(lo)*d[0] + math.cos(lo)*d[1]
    n = -math.sin(la)*math.cos(lo)*d[0] - math.sin(la)*math.sin(lo)*d[1] + math.cos(la)*d[2]
    u = math.cos(la)*math.cos(lo)*d[0] + math.cos(la)*math.sin(lo)*d[1] + math.sin(la)*d[2]
    return e, n, u

def solve(meas, tropo=True):
    """meas: list of (rho_corrected, T_gps, eph). Returns (x[3], cb, residuals, dop, elevations)."""
    x = np.zeros(3); cb = 0.0; trop = np.zeros(len(meas))
    for it in range(12):
        H, res, els = [], [], []
        for i, (rho, T, e) in enumerate(meas):
            pos, _ = nav.sat_state(e, T)
            r = np.linalg.norm(pos - x)
            tau = (r)/C_LIGHT
            th = nav.OMEGA_E*tau
            pos = np.array([pos[0]*math.cos(th) + pos[1]*math.sin(th), -pos[0]*math.sin(th) + pos[1]*math.cos(th), pos[2]])
            r = np.linalg.norm(pos - x)
            u = (pos - x)/r
            if tropo and np.linalg.norm(x) > 6e6:
                lat, lon, h = ecef_to_lla(x); la, lo = math.radians(lat), math.radians(lon)
                up = np.array([math.cos(la)*math.cos(lo), math.cos(la)*math.sin(lo), math.sin(la)])
                el = math.asin(float(np.dot(u, up)))
                trop[i] = 2.47/(math.sin(el) + 0.0121) * math.exp(-max(h, 0)/8000.0)
                els.append(math.degrees(el))
            else:
                els.append(0.0)
            res.append(rho - trop[i] - (r + cb)); H.append(np.append(-u, 1.0))
        H = np.array(H); res = np.array(res)
        dx, *_ = np.linalg.lstsq(H, res, rcond=None)
        x += dx[:3]; cb += dx[3]
        if np.linalg.norm(dx) < 1e-4: break
    dop = float(math.sqrt(np.trace(np.linalg.inv(H.T @ H)))) if len(meas) >= 4 else float("nan")
    return x, cb, res, dop, els

def build(track_dir, verbose=True):
    sats = []
    for f in sorted(glob.glob(track_dir + "/track_prn*.npz")):
        z = np.load(f); rec = {k: z[k] for k in z.files}
        o = nav.decode_sat(rec, verbose=verbose)
        if o["eph"] is None or "anchor" not in o:
            continue
        o["rec"] = rec
        sats.append(o)
    return sats

def pseudoranges(sats, n_ref):
    out = []
    for o in sats:
        w = o["win"]; S = w["S"]
        ep = int(np.argmin(np.abs(S - n_ref)))
        jst = o["e0"] + 20*o["anchor"]["bit_index"]
        d = o["rec"]["fd"][ep]/F_L1
        T_sv = o["anchor"]["tow_start"] + (w["j"][ep] - jst)*1e-3 + (n_ref - S[ep])/FS/(1.0 + d)
        out.append((o["prn"], T_sv, o["eph"]))
    t_ref = max(t for _, t, _ in out) + 0.070
    meas = []
    for prn, T_sv, e in out:
        _, clk = nav.sat_state(e, T_sv)
        T_gps = T_sv - clk
        meas.append((prn, C_LIGHT*(t_ref - T_gps), T_gps, e))
    return meas

if __name__ == "__main__":
    track_dir = sys.argv[1]
    sats = build(track_dir)
    print(f"\nsatellites with ephemeris + time anchor: {[o['prn'] for o in sats]}")
    ref = lla_to_ecef(*REF_LLA)
    rows = []
    for sec in range(6, 99, 1):
        n_ref = int(sec*FS) + 1234567
        m = pseudoranges(sats, n_ref)
        x, cb, res, dop, els = solve([(r, T, e) for _, r, T, e in m])
        lat, lon, h = ecef_to_lla(x)
        e_, n_, u_ = enu_err(x, ref)
        rows.append((sec, lat, lon, h, e_, n_, u_, dop, float(np.sqrt(np.mean(res**2)))))
    A = np.array(rows)
    print(f"{'t(s)':>5} {'lat':>10} {'lon':>10} {'h(m)':>8} {'dE':>7} {'dN':>7} {'dU':>7} {'PDOP+':>6} {'rms':>6}")
    for r in rows[::10]:
        print(f"{r[0]:5d} {r[1]:10.5f} {r[2]:10.5f} {r[3]:8.1f} {r[4]:7.1f} {r[5]:7.1f} {r[6]:7.1f} {r[7]:6.2f} {r[8]:6.1f}")
    h = np.hypot(A[:, 4], A[:, 5])
    print(f"\n{len(rows)} fixes with {len(sats)} satellites")
    print(f"median position  lat {np.median(A[:,1]):.5f}  lon {np.median(A[:,2]):.5f}  h {np.median(A[:,3]):.1f} m")
    print(f"horizontal error vs published GNSS-SDR fix: median {np.median(h):.1f} m  95% {np.percentile(h,95):.1f} m   vertical median {np.median(A[:,6]):+.1f} m")
    print(f"epoch-to-epoch scatter (1 sigma): E {A[:,4].std():.1f} m  N {A[:,5].std():.1f} m  U {A[:,6].std():.1f} m")
    if len(sys.argv) > 2:
        np.savetxt(sys.argv[2], A, delimiter=",", header="t_s,lat,lon,h_m,dE,dN,dU,dop,rms", comments="")
        print("saved", sys.argv[2])
