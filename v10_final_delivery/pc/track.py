"""
track.py -- Python reference tracker for the full CTTC recording (100 s, 100000 epochs).

Loop equations are COPIED from 02_track_reference.py / epoch_update_channel() in
main_stage3b.c (FLL for 50 epochs, then Costas PLL, plus first-order DLL, 1 ms coherent).
They are the same loops the board runs, so this file is the reference the hardware
telemetry is compared against (the project's M5 verification).

Differences from the 499-epoch reference script, all deliberate:
  * the window grid, sample offset and initial code phase come from acq.py;
  * initial code phase uses the correct sign (-frac), the old script used +frac;
  * the code-rate aid includes the measured offset K (ppm) from acq.py (about 0 here);
  * every epoch is recorded: Ip, Qp, fd, code phase at window start, carrier phase, E/L magnitudes.

Usage: python track.py IQ_BIN ACQ_JSON OUT_DIR [--epochs N] [--prns 1,11,...]
"""
import sys, json, math, argparse, time, os
import numpy as np
from multiprocessing import Pool
from gpslib import *

B_FLL, B_PLL, B_DLL, T_EP, FLL_EPOCHS = 5.0, 15.0, 1.0, 1e-3, 50
CORR_DIV = 4000.0

def track_one(job):
    path, sat, n_ep, K, out_dir, conj = job
    prn = sat["prn"]
    ca = gen_ca(prn)
    mm = np.memmap(path, dtype=np.int8, mode="r")
    k = sat["code_samples"]
    off = int(k) % N_1MS
    frac = k - int(k)
    cp = (-frac * CPS) % N_CHIPS               # replica chip phase at window sample 0
    fd = float(sat["doppler_hz"])
    carrier = 0.0
    nn = np.arange(N_1MS, dtype=np.float64)
    t = (nn / FS)
    prev_Ip = prev_Qp = 0.0
    err_prev = 0.0
    lock = 0
    rec = {k_: np.zeros(n_ep, np.float64) for k_ in ("fd", "cp", "carrier", "Ip", "Qp", "Ie", "Qe", "Il", "Ql")}
    t0 = time.time()
    done = 0
    for ep in range(n_ep):
        s = (off + ep*N_1MS) * 2
        raw = mm[s: s + 2*N_1MS]
        if raw.size < 2*N_1MS:
            break
        x = raw[0::2].astype(np.float32) + 1j*raw[1::2].astype(np.float32)
        if conj:                               # v10: acq json conj=true -> file is stored I-jQ (as acq.py --conj)
            x = np.conj(x)
        rec["fd"][ep], rec["cp"][ep], rec["carrier"][ep] = fd, cp, carrier

        lo = np.exp(-1j*(2*np.pi*fd*t + carrier)).astype(np.complex64)
        bb = x * lo
        rate = CPS * (1.0 + fd/F_L1 + K)
        chip = cp + nn*rate
        ie = np.floor((chip - 0.5) % N_CHIPS).astype(np.int32)
        ip_ = np.floor(chip % N_CHIPS).astype(np.int32)
        il = np.floor((chip + 0.5) % N_CHIPS).astype(np.int32)
        E, P, L = ca[ie], ca[ip_], ca[il]
        Ie = float(np.dot(bb.real, E))/CORR_DIV; Qe = float(np.dot(bb.imag, E))/CORR_DIV
        Ip = float(np.dot(bb.real, P))/CORR_DIV; Qp = float(np.dot(bb.imag, P))/CORR_DIV
        Il = float(np.dot(bb.real, L))/CORR_DIV; Ql = float(np.dot(bb.imag, L))/CORR_DIV
        rec["Ip"][ep], rec["Qp"][ep] = Ip, Qp
        rec["Ie"][ep], rec["Qe"][ep], rec["Il"][ep], rec["Ql"][ep] = Ie, Qe, Il, Ql

        # state advance for next epoch (same order as the reference: uses fd BEFORE this epoch's update)
        carrier = (carrier + 2*np.pi*fd*N_1MS/FS) % (2*np.pi)
        cp = math.fmod(cp + N_1MS * F_CODE*(1.0 + fd/F_L1 + K)/FS, N_CHIPS)

        Em, Lm = math.hypot(Ie, Qe), math.hypot(Il, Ql)
        lock += 1
        if lock < FLL_EPOCHS:
            if lock >= 2:
                dot = Ip*prev_Ip + Qp*prev_Qp
                cross = Ip*prev_Qp - Qp*prev_Ip
                if dot != 0.0:
                    fd -= (B_FLL/0.25) * math.atan(cross/dot)/(2*math.pi)
        else:
            if Ip != 0.0:
                e = math.atan(Qp/Ip)/(2*math.pi)
                W = B_PLL/0.53
                fd += 1.4*W*(e - err_prev) + W*W*e*T_EP
                err_prev = e
        if Em + Lm > 0.0:
            cp -= (B_DLL/0.25) * ((Em - Lm)/(Em + Lm)/2.0) * T_EP
        prev_Ip, prev_Qp = Ip, Qp
        done = ep + 1
        if ep % 10000 == 0:
            print(f"PRN {prn:2d} ep {ep:6d}  fd {fd:+9.2f}  |P| {math.hypot(Ip,Qp):.3f}  ({time.time()-t0:.0f}s)", flush=True)
    rec = {k_: v[:done] for k_, v in rec.items()}
    np.savez(os.path.join(out_dir, f"track_prn{prn:02d}.npz"), prn=prn, off=off, frac=frac, **rec)
    mag = np.hypot(rec["Ip"], rec["Qp"])
    return prn, done, float(mag[:1000].mean()), float(mag[-1000:].mean()), float(rec["fd"][-1])

if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("iq"); ap.add_argument("acq"); ap.add_argument("out")
    ap.add_argument("--epochs", type=int, default=100000)
    ap.add_argument("--prns", default=None)
    a = ap.parse_args()
    os.makedirs(a.out, exist_ok=True)
    acq = json.load(open(a.acq))
    K = acq.get("K_tracker_ppm", 0.0) * 1e-6
    sats = [s for s in acq["sats"] if s["metric"] >= 20 and (a.prns is None or str(s["prn"]) in a.prns.split(","))]
    conj = bool(acq.get("conj", False))
    print("tracking PRNs", [s["prn"] for s in sats], "K =", K, "conj =", conj, flush=True)
    with Pool(len(sats)) as p:
        for r in p.imap_unordered(track_one, [(a.iq, s, a.epochs, K, a.out, conj) for s in sats]):
            print("DONE PRN %d epochs %d  |P| first1000 %.3f last1000 %.3f  fd_final %.2f" % r, flush=True)
