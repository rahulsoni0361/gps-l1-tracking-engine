"""
make_iq_conj.py -- convert the CTTC recording to the project's original sample convention.

The original client file (Pocket SDR, L1_20211202_084700_4MHz_IQ.bin) is read everywhere in this
project as s = I - jQ: the delivered M1 loaders do it explicitly and the PL correlator treats the raw
bytes the same way. The CTTC recording (as prepared by cttc_prep.py) is I + jQ.

Negating Q once, here, makes the CTTC file look like the original to every existing reader, so no
loader, no RTL and no PC client needs a conjugation switch. It is lossless: cttc_prep.py clipped to
+-127, so -Q never overflows int8 (checked below).

Doppler is NOT shifted. The front-end LO offset puts the satellites at +5.5..+12 kHz. Rotating the
file down would break code-Doppler aiding (code rate is derived from carrier Doppler, and the measured
code/carrier slope is 0.9996, i.e. LO and sample clock share a reference). The search span is widened
instead (01_acquire.py).

Usage: python make_iq_conj.py SRC_8BIT_BIN DST_BIN
"""
import sys, json, hashlib
import numpy as np

src, dst = sys.argv[1], sys.argv[2]
CHUNK = 64 * 1024 * 1024                      # bytes, even, so I/Q pairs never split
mm = np.memmap(src, dtype=np.int8, mode="r")
assert mm.size % 2 == 0
h = hashlib.sha256()
with open(dst, "wb") as fo:
    for s in range(0, mm.size, CHUNK):
        b = np.array(mm[s:s + CHUNK])
        if b[1::2].min() == -128:
            raise SystemExit("Q contains -128: negation would overflow int8")
        b[1::2] = -b[1::2]
        fo.write(b.tobytes()); h.update(b.tobytes())
meta = dict(src=src, dst=dst, convention="read as I - jQ (same as original Pocket SDR client file)",
            fs_hz=4e6, n_complex=mm.size // 2, seconds=mm.size / 2 / 4e6, sha256=h.hexdigest())
json.dump(meta, open(dst + ".json", "w"), indent=2)
print(json.dumps(meta, indent=2))
