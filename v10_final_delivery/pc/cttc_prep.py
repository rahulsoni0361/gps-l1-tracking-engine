"""
cttc_prep.py -- convert the CTTC 2013 GNSS-SDR recording (int16 I/Q, 4 MS/s, 100 s)
into the int8 interleaved I/Q format the tracking engine consumes.

Why requantise:  the engine and every script in this project read int8 I,Q pairs.
Scale choice:    derived from the measured RMS of the reference file (Pocket SDR
                 L1_..._4MHz_IQ.bin) so correlator magnitudes sit in the range the thresholds
                 (MAG_MIN etc.) were tuned on. Both RMS values are measured and printed.
DC:              the USRP/DBSRX front-end leaves a DC offset; it is measured from the first
                 chunk and removed (a DC term correlates with a zero-Doppler tone).

Usage:  python cttc_prep.py RAW_DAT REF_IQ_BIN OUT_BIN
"""
import sys, json
import numpy as np

raw_path, ref_path, out_path = sys.argv[1:4]
CHUNK = 20_000_000                       # complex samples per chunk

ref = np.fromfile(ref_path, dtype=np.int8, count=8_000_000).astype(np.float64)
ref_rms = float(np.sqrt(np.mean(ref ** 2)))
print(f"reference file RMS (per rail): {ref_rms:.2f}", flush=True)

mm = np.memmap(raw_path, dtype=np.int16, mode="r")
n_cplx = mm.size // 2
print(f"raw: {n_cplx} complex samples = {n_cplx/4e6:.3f} s", flush=True)

head = np.asarray(mm[: 2 * 4_000_000], dtype=np.float64)
dc_i, dc_q = head[0::2].mean(), head[1::2].mean()
rms_raw = float(np.sqrt(np.mean((head[0::2] - dc_i) ** 2 + (head[1::2] - dc_q) ** 2) / 2))
scale = ref_rms / rms_raw
print(f"raw DC: I={dc_i:.2f} Q={dc_q:.2f}  raw RMS (per rail, DC removed): {rms_raw:.2f}  scale={scale:.5f}", flush=True)

clip = 0
with open(out_path, "wb") as fo:
    for s in range(0, mm.size, 2 * CHUNK):
        blk = np.asarray(mm[s: s + 2 * CHUNK], dtype=np.float32)
        blk[0::2] -= dc_i
        blk[1::2] -= dc_q
        blk *= scale
        q = np.rint(blk)
        clip += int(np.count_nonzero(np.abs(q) > 127))
        fo.write(np.clip(q, -127, 127).astype(np.int8).tobytes())
        print(f"  {(s//2 + CHUNK)/4e6:6.1f} s", flush=True)

meta = dict(src=raw_path, out=out_path, fs=4e6, n_complex=n_cplx, dc_i=float(dc_i), dc_q=float(dc_q),
            raw_rms=rms_raw, ref_rms=ref_rms, scale=float(scale), clipped=clip)
json.dump(meta, open(out_path + ".json", "w"), indent=2)
print("done", meta, flush=True)
