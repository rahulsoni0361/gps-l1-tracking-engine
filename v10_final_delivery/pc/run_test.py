"""
run_test.py -- one-command acceptance test of the GPS tracker board (bare-metal or Linux server).

    python run_test.py              full test, about 10 minutes: 5 satellites x 99 s + position fix
    python run_test.py --quick      smoke test, about 2 minutes: 1 satellite x 20 s
    python run_test.py --host 192.168.1.10     skip auto-discovery

What it does, in order:
  1. checks the recording is in ../data and finds the board on the network (find_board.py);
  2. computes the floating-point reference once (track.py; reused on later runs);
  3. streams the recording to the board (m4_client.py) - pass A: PRN 1, 23, 17, 11; pass B: PRN 20;
  4. compares every epoch of the board's results with the reference;
  5. decodes the navigation message and computes the position from the board's results only (pvt.py);
  6. writes TEST_RESULT.txt with every check, its measured value, its limit and PASS/FAIL.

Pass rules (fixed in advance; same as the verification record):
  * every epoch requested was processed and returned by the board;
  * lock: prompt magnitude over the last 1000 ms > 0.15 for every satellite (no-lock floor ~0.04);
  * agreement with the reference, per satellite: mean |Doppler difference| <= 5 Hz and its 99.9th
    percentile <= 10 Hz (after the first 500 ms). Single epochs above 20 Hz are counted and reported;
    on PRN 17 and 23 a few occur at navigation-bit boundaries and are expected (see verification record);
  * full test only: ephemeris for all 5 satellites, >= 90 position fixes, median horizontal error <= 25 m
    from the published reference position of this recording.
"""
import sys, os, re, time, argparse, subprocess, datetime
import numpy as np
from find_board import find

HERE = os.path.dirname(os.path.abspath(__file__))
DATA = os.path.normpath(os.path.join(HERE, "..", "data"))
IQ = os.path.join(DATA, "cttc_L1_4MHz_IQ.bin")
ACQ = os.path.join(DATA, "acq_v10.json")
RUN = os.path.join(HERE, "run")
PY = sys.executable

ap = argparse.ArgumentParser()
ap.add_argument("--host"); ap.add_argument("--quick", action="store_true")
a = ap.parse_args()
os.makedirs(RUN, exist_ok=True)
checks, log = [], []

def say(s):
    print(s, flush=True); log.append(s)

def check(name, ok, measured, limit):
    checks.append((name, "PASS" if ok else "FAIL", measured, limit))
    say(f"  [{'PASS' if ok else 'FAIL'}] {name}: {measured}   (limit: {limit})")
    return ok

def run(args, tag):
    """Run a step, showing its output live; the full output goes to run/<tag>.log, the last lines to the result."""
    say(f"\n$ python {' '.join(os.path.basename(x) if os.path.isabs(x) else x for x in args)}")
    p = subprocess.Popen([PY, "-u"] + args, cwd=HERE, stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                         text=True, bufsize=1)
    lines = []
    for line in p.stdout:
        print("    " + line.rstrip(), flush=True)
        lines.append(line.rstrip())
    p.wait()
    out = "\n".join(lines)
    open(os.path.join(RUN, tag + ".log"), "w").write(out)
    log.extend("    " + l for l in lines[-6:])
    return p.returncode, out

def finish():
    overall = all(c[1] == "PASS" for c in checks) and checks
    lines = ["GPS L1 C/A tracker - acceptance test result",
             f"date      : {datetime.datetime.now():%Y-%m-%d %H:%M:%S}",
             f"mode      : {'quick (1 satellite, 20 s)' if a.quick else 'full (5 satellites, 99 s, position fix)'}",
             f"board     : {host}", "",
             f"{'check':58s} {'result':6s}  measured  |  limit"]
    lines += [f"{n:58s} {r:6s}  {m}  |  {l}" for n, r, m, l in checks]
    lines += ["", f"OVERALL: {'PASS' if overall else 'FAIL'}", "", "---- run log ----"] + log
    open(os.path.join(HERE, "TEST_RESULT.txt"), "w", encoding="utf-8").write("\n".join(lines) + "\n")
    print(f"\nOVERALL: {'PASS' if overall else 'FAIL'}   (details: {os.path.join(HERE, 'TEST_RESULT.txt')})")
    sys.exit(0 if overall else 1)

# 1. data + board ---------------------------------------------------------------------------------
host = a.host or "-"
if not check("recording present (data/cttc_L1_4MHz_IQ.bin, 800,000,000 bytes)",
             os.path.exists(IQ) and os.path.getsize(IQ) == 800_000_000,
             f"{os.path.getsize(IQ):,} bytes" if os.path.exists(IQ) else "missing", "800,000,000 bytes"):
    finish()
if not a.host:
    say("finding the board on the network (UDP broadcast, port 8081) ...")
    host = find(timeout=5.0)
if not check("board found on the network", bool(host), host or "no answer", "board replies to discovery"):
    say("  Fallbacks: read 'Board IP:' on the serial port (115200 8N1) and run with --host <IP>; or connect")
    say("  PC and board with one cable, set the PC adapter to 192.168.1.2/255.255.255.0, use --host 192.168.1.10.")
    host = "-"; finish()

# 2. reference --------------------------------------------------------------------------------------
n_ep = 20000 if a.quick else 99000
ref = os.path.join(HERE, "ref_quick" if a.quick else "ref")
prns_ref = ["--prns", "1"] if a.quick else []
need = ["track_prn01.npz"] if a.quick else [f"track_prn{p:02d}.npz" for p in (1, 11, 17, 20, 23)]
if not all(os.path.exists(os.path.join(ref, f)) for f in need):
    say(f"computing the floating-point reference once ({n_ep} epochs; a few minutes) ...")
    run(["track.py", IQ, ACQ, ref, "--epochs", str(n_ep)] + prns_ref, "reference")

# 3. stream to the board --------------------------------------------------------------------------
passes = [("pass_quick", "1")] if a.quick else [("passA", "1,23,17,11"), ("passB", "20")]
for tag, prns in passes:
    out_dir = os.path.join(RUN, tag)
    t0 = time.time()
    rc, out = run(["m4_client.py", IQ, ACQ, out_dir, "--host", host, "--prns", prns, "--epochs", str(n_ep)], tag)
    m = re.search(r"streamed (\d+) epochs in ([\d.]+) s", out)
    got = int(m.group(1)) if m else 0
    check(f"{tag}: all epochs processed by the board (PRN {prns})", rc == 0 and got == n_ep,
          f"{got} epochs" + (f" in {m.group(2)} s" if m else ""), f"{n_ep} epochs")

# 4. compare with the reference -------------------------------------------------------------------
sats = [1] if a.quick else [1, 23, 17, 11, 20]
for prn in sats:
    tag = "pass_quick" if a.quick else ("passB" if prn == 20 else "passA")
    f_hw, f_ref = os.path.join(RUN, tag, f"track_prn{prn:02d}.npz"), os.path.join(ref, f"track_prn{prn:02d}.npz")
    if not (os.path.exists(f_hw) and os.path.exists(f_ref)):
        check(f"PRN {prn:2d}: results available", False, "missing", "present"); continue
    h, r = np.load(f_hw), np.load(f_ref)
    n = min(h["fd"].size, r["fd"].size)
    P = np.hypot(h["Ip"][:n], h["Qp"][:n])
    d = (h["fd"][:n] - r["fd"][:n])[500:]
    check(f"PRN {prn:2d}: tracking lock (|P| last 1000 ms)", P[-1000:].mean() > 0.15,
          f"{P[-1000:].mean():.3f}", "> 0.15")
    m_abs, p999 = abs(d.mean()), np.percentile(np.abs(d), 99.9)
    over = int((np.abs(d) > 20).sum())
    check(f"PRN {prn:2d}: Doppler vs reference (mean | 99.9th pct)", m_abs <= 5 and p999 <= 10,
          f"{d.mean():+.2f} Hz | {p999:.2f} Hz  ({over} single epochs > 20 Hz)", "<= 5 Hz | <= 10 Hz")

# 5. navigation + position (full test only) ---------------------------------------------------------
if not a.quick:
    allsat = os.path.join(RUN, "all5")
    os.makedirs(allsat, exist_ok=True)
    for tag in ("passA", "passB"):
        for f in os.listdir(os.path.join(RUN, tag)):
            if f.endswith(".npz"):
                with open(os.path.join(RUN, tag, f), "rb") as s, open(os.path.join(allsat, f), "wb") as o:
                    o.write(s.read())
    rc, out = run(["pvt.py", allsat, os.path.join(RUN, "pvt.csv")], "pvt")
    eph = len(re.findall(r"ephemeris OK", out))
    m_fix = re.search(r"(\d+) fixes with (\d+) satellites", out)
    m_h = re.search(r"horizontal error .*?median ([\d.]+) m\s+95% ([\d.]+) m", out)
    check("navigation decode: satellites with ephemeris", eph == 5, f"{eph} of 5", "5 of 5")
    nfix = int(m_fix.group(1)) if m_fix else 0
    check("position fixes", nfix >= 90, f"{nfix}", ">= 90")
    med = float(m_h.group(1)) if m_h else 1e9
    check("median horizontal error vs published fix", med <= 25,
          f"{med:.1f} m (95%: {m_h.group(2)} m)" if m_h else "no fix", "<= 25 m")
finish()
