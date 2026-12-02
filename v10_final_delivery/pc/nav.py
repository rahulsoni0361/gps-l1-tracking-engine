"""
nav.py -- navigation-message recovery from per-epoch tracking output (PC side).

Input  : per-satellite arrays from track.py, OR the same fields received as board telemetry
         (Ip, Qp, fd, cp = replica code phase at window start, window start sample).
Output : bit sync, 20 ms bits, subframe sync (preamble + 6-bit parity on all 10 words),
         ephemeris from subframes 1-3, and a map  code-period index -> GPS transmit time.

Ambiguities handled:
  * Costas PLL gives a 180 degree phase ambiguity -> every candidate subframe is tried in both
    polarities; the preamble AND the parity of all 10 words must pass.
  * Window grid is a fixed 4000-sample grid while the code period is 4000/(1+d) samples, so the
    code start walks through the window. The code-period index j is reconstructed from the
    code phase, and each window is assigned to the code period that dominates it.
"""
import math
import numpy as np
from gpslib import *

PRE = np.array([1, 0, 0, 0, 1, 0, 1, 1], np.int8)
_PM = [([1,2,3,5,6,10,11,12,13,14,17,18,20,23], 29), ([2,3,4,6,7,11,12,13,14,15,18,19,21,24], 30),
       ([1,3,4,5,7,8,12,13,14,15,16,19,20,22], 29), ([2,4,5,6,8,9,13,14,15,16,17,20,21,23], 30),
       ([1,3,5,6,7,9,10,14,15,16,17,18,21,22,24], 30), ([3,5,6,8,9,10,11,13,15,19,22,23,24], 29)]

def windows(rec, K=0.0):
    """Code-start sample S, code-period index j and dominant period jd for every window."""
    cp, fd = rec["cp"], rec["fd"]
    n = len(cp)
    off = int(rec["off"])
    N0 = off + np.arange(n, dtype=np.int64) * N_1MS
    rate = CPS * (1.0 + fd / F_L1 + K)
    S = N0 + ((-cp) % N_CHIPS) / rate
    f = (S - N0) / N_1MS
    dj = np.round(np.diff(S) / N_1MS).astype(np.int64)
    j = np.concatenate([[0], np.cumsum(dj)])
    jd = j - (f > 0.5).astype(np.int64)
    return dict(N0=N0, S=S, f=f, j=j, jd=jd)

def bit_sync(Ip, jd, skip=3000):
    """Return e0 (jd mod 20 of a bit start) and the transition histogram."""
    s = np.sign(Ip[skip:]); jj = jd[skip:]
    chg = (s[1:] != s[:-1]) & (np.diff(jj) == 1) & (s[1:] != 0) & (s[:-1] != 0)
    hist = np.bincount(jj[1:][chg] % 20, minlength=20)
    return int(hist.argmax()), hist

def make_bits(Ip, jd, e0):
    """Integrate Ip over each 20-period bit. Returns (k0, bits 0/1, strength)."""
    kk = (jd - e0) // 20
    k0, k1 = int(kk.min()) + 1, int(kk.max()) - 1
    bits, strg = [], []
    sums = np.bincount((kk - k0 + 1).clip(0), weights=Ip, minlength=k1 - k0 + 3)
    for k in range(k0, k1 + 1):
        v = sums[k - k0 + 1]
        bits.append(1 if v > 0 else 0); strg.append(abs(v))
    return k0, np.array(bits, np.int8), np.array(strg)

def parity_word(B, i0):
    """Check word at bit index i0 (needs B[i0-2], B[i0-1]); returns (ok, 24 corrected data bits)."""
    w = B[i0:i0 + 30].astype(np.int8)
    d29, d30 = int(B[i0 - 2]), int(B[i0 - 1])
    d = w[:24] ^ d30
    ok = True
    for k, (taps, which) in enumerate(_PM):
        p = (d29 if which == 29 else d30)
        for t in taps:
            p ^= int(d[t - 1])
        if p != int(w[24 + k]):
            ok = False; break
    return ok, d

def scan_subframes(B):
    """Find every position that is a valid subframe in either polarity."""
    found = []
    n = len(B)
    for pol in (0, 1):
        Bp = (B ^ pol).astype(np.int8)
        cand = np.where(np.all(np.lib.stride_tricks.sliding_window_view(Bp, 8) == PRE, axis=1))[0]
        for p in cand:
            if p < 2 or p + 300 > n:
                continue
            data = np.zeros(300, np.int8); good = True
            for w in range(10):
                ok, d = parity_word(Bp, p + 30 * w)
                if not ok:
                    good = False; break
                data[w * 30: w * 30 + 24] = d
            if not good:
                continue
            tow_cnt = int("".join(map(str, data[30:47])), 2)
            sfid = int("".join(map(str, data[30 + 19: 30 + 22])), 2)
            found.append(dict(p=int(p), pol=pol, sfid=sfid, tow_cnt=tow_cnt, data=data))
    found.sort(key=lambda x: x["p"])
    return found

def _f(data, ranges, signed=False):
    bits = np.concatenate([data[a - 1:b] for a, b in ranges])
    v = int("".join(map(str, bits)), 2)
    if signed and bits[0] == 1:
        v -= 1 << len(bits)
    return v

def parse_ephemeris(sf1, sf2, sf3):
    P = math.pi
    e = {}
    d = sf1["data"]
    e["week"] = _f(d, [(61, 70)])
    e["health"] = _f(d, [(77, 82)])
    e["iodc"] = (_f(d, [(83, 84)]) << 8) | _f(d, [(211, 218)])
    e["tgd"] = _f(d, [(197, 204)], True) * 2.0**-31
    e["toc"] = _f(d, [(219, 234)]) * 16.0
    e["af2"] = _f(d, [(241, 248)], True) * 2.0**-55
    e["af1"] = _f(d, [(249, 264)], True) * 2.0**-43
    e["af0"] = _f(d, [(271, 292)], True) * 2.0**-31
    d = sf2["data"]
    e["iode2"] = _f(d, [(61, 68)])
    e["crs"] = _f(d, [(69, 84)], True) * 2.0**-5
    e["dn"] = _f(d, [(91, 106)], True) * 2.0**-43 * P
    e["m0"] = _f(d, [(107, 114), (121, 144)], True) * 2.0**-31 * P
    e["cuc"] = _f(d, [(151, 166)], True) * 2.0**-29
    e["ecc"] = _f(d, [(167, 174), (181, 204)]) * 2.0**-33
    e["cus"] = _f(d, [(211, 226)], True) * 2.0**-29
    e["sqrta"] = _f(d, [(227, 234), (241, 264)]) * 2.0**-19
    e["toe"] = _f(d, [(271, 286)]) * 16.0
    d = sf3["data"]
    e["cic"] = _f(d, [(61, 76)], True) * 2.0**-29
    e["om0"] = _f(d, [(77, 84), (91, 114)], True) * 2.0**-31 * P
    e["cis"] = _f(d, [(121, 136)], True) * 2.0**-29
    e["i0"] = _f(d, [(137, 144), (151, 174)], True) * 2.0**-31 * P
    e["crc"] = _f(d, [(181, 196)], True) * 2.0**-5
    e["w"] = _f(d, [(197, 204), (211, 234)], True) * 2.0**-31 * P
    e["omdot"] = _f(d, [(241, 264)], True) * 2.0**-43 * P
    e["iode3"] = _f(d, [(271, 278)])
    e["idot"] = _f(d, [(279, 292)], True) * 2.0**-43 * P
    return e

MU, OMEGA_E, F_REL = 3.986005e14, 7.2921151467e-5, -4.442807633e-10

def sat_state(e, t):
    """ECEF position (m) and clock correction (s, relativistic and TGD included) at SV time t (s of week)."""
    A = e["sqrta"] ** 2
    n = math.sqrt(MU / A**3) + e["dn"]
    tk = (t - e["toe"] + 302400) % 604800 - 302400
    M = e["m0"] + n * tk
    E = M
    for _ in range(12):
        E = M + e["ecc"] * math.sin(E)
    sE, cE = math.sin(E), math.cos(E)
    nu = math.atan2(math.sqrt(1 - e["ecc"]**2) * sE, cE - e["ecc"])
    phi = nu + e["w"]
    s2, c2 = math.sin(2*phi), math.cos(2*phi)
    u = phi + e["cus"]*s2 + e["cuc"]*c2
    r = A*(1 - e["ecc"]*cE) + e["crs"]*s2 + e["crc"]*c2
    i = e["i0"] + e["cis"]*s2 + e["cic"]*c2 + e["idot"]*tk
    xp, yp = r*math.cos(u), r*math.sin(u)
    om = e["om0"] + (e["omdot"] - OMEGA_E)*tk - OMEGA_E*e["toe"]
    co, so, ci, si = math.cos(om), math.sin(om), math.cos(i), math.sin(i)
    pos = np.array([xp*co - yp*ci*so, xp*so + yp*ci*co, yp*si])
    dt = (t - e["toc"] + 302400) % 604800 - 302400
    clk = e["af0"] + e["af1"]*dt + e["af2"]*dt*dt + F_REL*e["ecc"]*e["sqrta"]*sE - e["tgd"]
    return pos, clk

def decode_sat(rec, K=0.0, verbose=True):
    """Full nav decode for one tracked satellite. Returns dict or None."""
    w = windows(rec, K)
    e0, hist = bit_sync(rec["Ip"], w["jd"])
    strength = hist[e0] / max(1, hist.sum())
    k0, B, strg = make_bits(rec["Ip"], w["jd"], e0)
    sfs = scan_subframes(B)
    out = dict(prn=int(rec["prn"]), win=w, e0=e0, k0=k0, bits=B, n_bits=len(B), sync_frac=float(strength), subframes=sfs)
    # ephemeris: latest consistent set 1,2,3 (IODE match)
    eph = None
    for a in sfs:
        if a["sfid"] != 1: continue
        for b in sfs:
            if b["sfid"] != 2 or not (0 < b["p"] - a["p"] <= 600): continue
            for c in sfs:
                if c["sfid"] != 3 or not (0 < c["p"] - b["p"] <= 600): continue
                e = parse_ephemeris(a, b, c)
                if e["iode2"] == e["iode3"] == (e["iodc"] & 0xFF):
                    eph = e; out["eph_p"] = (a["p"], b["p"], c["p"])
    out["eph"] = eph
    if sfs:
        a = sfs[0]                                  # time anchor: any valid subframe
        out["anchor"] = dict(bit_index=k0 + a["p"], tow_start=(a["tow_cnt"] - 1) * 6.0)
    if verbose:
        ids = [s["sfid"] for s in sfs]
        print(f"PRN {out['prn']:2d}: bit edge e0={e0:2d} ({strength*100:4.1f}% of transitions)  bits {len(B)}  "
              f"valid subframes {len(sfs)} ids {ids[:12]}  ephemeris {'OK' if eph else 'missing'}", flush=True)
    return out
