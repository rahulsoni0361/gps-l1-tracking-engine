"""
GPS L1 C/A Acquisition — Client File (4MHz Complex IQ)
=======================================================
v10 (2026-10-19): Milestone 1 re-run on the CTTC 2013 recording.
File: ../data/cttc_L1_4MHz_IQ.bin  (made by ../tools/make_iq_conj.py)
Format: int8 interleaved IQ, same convention as the original Pocket SDR file (read as I - jQ)
Sample rate: 4.000 MHz
IF: 0 Hz (zero-IF / direct conversion)
Duration: 100 s; acquisition uses the first 10 ms.

Zero-IF means the signal is already at baseband.
Carrier wipeoff only needs to remove the Doppler shift, not the IF.

v10 changes vs the June delivery (each marked "v10:" in the code):
  1. file paths relative to this folder;
  2. Doppler search widened to +-12 kHz: the CTTC front-end LO offset puts the
     satellites at +5.5..+12 kHz, outside the delivered +-5 kHz;
  3. load only the samples acquisition uses (the new file is 800 MB, not 4 MB).
Nothing else changed.
"""

import numpy as np
import json, os, time

HERE        = os.path.dirname(os.path.abspath(__file__))                         # v10: relative paths
# recording: ../data (working tree) or ../../data (delivery package: source/m1_python -> data/)
DATA_FILE   = next((p for p in (os.path.join(HERE, '..', 'data', 'cttc_L1_4MHz_IQ.bin'),
                                os.path.join(HERE, '..', '..', 'data', 'cttc_L1_4MHz_IQ.bin')) if os.path.exists(p)),
                   os.path.join(HERE, '..', '..', 'data', 'cttc_L1_4MHz_IQ.bin'))
OUTPUT_JSON = os.path.join(HERE, 'results', 'acquisition_results.json')

FS          = 4.000e6        # sample rate Hz
F_IF        = 0.0            # zero-IF
F_CODE      = 1.023e6        # C/A chip rate Hz
N_1MS       = int(FS / 1e3)  # 4000 samples per epoch
N_CHIPS     = 1023
CPS         = F_CODE / FS    # chips per sample = 0.25575

DOPPLER_MIN  = -12000        # v10: was -5000 (CTTC LO offset, see header)
DOPPLER_MAX  = +12000        # v10: was +5000
DOPPLER_STEP =  250
SNR_THRESHOLD = 3.5

# G2 LFSR tap pairs per ICD-GPS-200, Table 3-Ia (1-indexed, converted to 0-indexed in gen_ca)
G2_TAPS = {
     1:(2,6),  2:(3,7),  3:(4,8),  4:(5,9),  5:(1,9),  6:(2,10),
     7:(1,8),  8:(2,9),  9:(3,10),10:(2,3), 11:(3,4), 12:(5,6),
    13:(6,7), 14:(7,8), 15:(8,9), 16:(9,10),17:(1,4), 18:(2,5),
    19:(3,6), 20:(4,7), 21:(5,8), 22:(6,9), 23:(1,3), 24:(4,6),
    25:(5,7), 26:(6,8), 27:(7,9), 28:(8,10),29:(1,6), 30:(2,7),
    31:(3,8), 32:(4,9),
}

def gen_ca(prn):
    t1,t2 = G2_TAPS[prn]; t1-=1; t2-=1
    g1=[1]*10; g2=[1]*10
    c=np.empty(N_CHIPS, dtype=np.float32)
    for i in range(N_CHIPS):
        chip=(g1[9]^g2[t1]^g2[t2])&1
        c[i]=1.0-2.0*chip
        g1=[(g1[2]^g1[9])&1]+g1[:9]
        g2=[(g2[1]^g2[2]^g2[5]^g2[7]^g2[8]^g2[9])&1]+g2[:9]
    return c

def upsample_ca(code):
    idx = (np.arange(N_1MS) * CPS).astype(int) % N_CHIPS
    return code[idx]

def load_samples(path):
    """Load interleaved IQ int8 file, return complex64 array."""
    raw = np.fromfile(path, dtype=np.int8, count=2 * 10 * N_1MS)   # v10: first 10 ms only (acquire() uses 10 epochs)
    I = raw[0::2].astype(np.float32)
    Q = raw[1::2].astype(np.float32)
    return (I - 1j*Q).astype(np.complex64)

def acquire(samples, num_epochs=10):
    t = np.arange(N_1MS, dtype=np.float64) / FS
    doppler_bins = np.arange(DOPPLER_MIN, DOPPLER_MAX+1, DOPPLER_STEP)

    wipeoffs = np.exp(-2j * np.pi * doppler_bins[:, np.newaxis] * t).astype(np.complex64)

    ca_ffts = {}
    for prn in range(1,33):
        ca_up = upsample_ca(gen_ca(prn))
        ca_ffts[prn] = np.conj(np.fft.fft(ca_up.astype(np.complex64)))

    results = []
    print(f"[acq] {len(doppler_bins)} Doppler bins x 32 PRNs ({num_epochs} epochs)")

    for prn in range(1,33):
        ca_fft = ca_ffts[prn]
        corr_power_sum = np.zeros((len(doppler_bins), N_1MS), dtype=np.float32)

        for ep in range(num_epochs):
            start_idx = ep * N_1MS
            if start_idx + N_1MS > len(samples):
                break
            seg = samples[start_idx : start_idx + N_1MS]
            bb = seg * wipeoffs
            bb_fft = np.fft.fft(bb, axis=1)
            corr_fft = bb_fft * ca_fft[np.newaxis, :]
            corr = np.fft.ifft(corr_fft, axis=1)
            corr_power_sum += np.abs(corr).astype(np.float32) ** 2

        peak_idx = np.unravel_index(np.argmax(corr_power_sum), corr_power_sum.shape)
        peak_val = corr_power_sum[peak_idx]
        mean_val = corr_power_sum.mean()

        snr = float(np.sqrt(peak_val / mean_val)) if mean_val > 0 else 0.0
        best_dopp = float(doppler_bins[peak_idx[0]])
        best_phase = int(peak_idx[1])
        code_phase = best_phase * CPS

        detected = snr >= SNR_THRESHOLD
        if detected:
            print(f"  PRN{prn:2d}  Doppler={best_dopp:+7.0f}Hz  "
                  f"code={code_phase:7.2f}chips  SNR={snr:.2f}x")
        results.append({
            "prn": prn, "detected": detected,
            "doppler_hz": best_dopp,
            "code_phase_chips": round(code_phase,3),
            "code_phase_samp": best_phase,
            "snr": round(snr,3)
        })
    return results

def main():
    print("="*55)
    print("  GPS L1 C/A Acquisition — 4MHz IQ Client File")
    print("="*55)
    os.makedirs(os.path.dirname(OUTPUT_JSON), exist_ok=True)                    # v10: relative paths
    print(f"[load] {DATA_FILE}")
    samples = load_samples(DATA_FILE)
    print(f"[load] {len(samples):,} complex samples  ({len(samples)/FS*1000:.0f} ms)")
    print(f"[info] Format: zero-IF IQ, Fs={FS/1e6:.3f}MHz, chips/sample={CPS:.5f}")

    t0 = time.time()
    results = acquire(samples)
    print(f"\n[acq] done in {time.time()-t0:.1f}s")

    detected = [r for r in results if r["detected"]]
    print(f"\n[result] {len(detected)} satellites detected")

    out = {
        "file": os.path.basename(DATA_FILE),
        "fs_hz": FS, "f_if_hz": F_IF,
        "format": "complex IQ zero-IF",
        "doppler_step_hz": DOPPLER_STEP,
        "snr_threshold": SNR_THRESHOLD,
        "all_prns": results
    }
    with open(OUTPUT_JSON,"w") as f:
        json.dump(out, f, indent=2)
    print(f"[saved] {OUTPUT_JSON}")

if __name__ == "__main__":
    main()
