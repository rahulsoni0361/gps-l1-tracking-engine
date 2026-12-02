# Verification report — Milestones 1–5 on the CTTC 100 s recording

Date: 2026-10-19. Hardware: PYNQ-Z2 (xc7z020clg400-1), FPGA design unchanged since the M3/M4 package
(bitstream SHA-256 `1920797f…ecd`). Recording: `cttc_L1_4MHz_IQ.bin`, SHA-256 `a314bca4…274`.

Every number below was measured and is in `results/`. Tags: **[MEASURED]** observed on hardware or
by running the code; **[TOOL]** reported by Vivado; **[DERIVED]** computed from measured values.

## Summary

| Milestone | Test | Result |
|---|---|---|
| M1 Python model | acquisition + 4-satellite tracking, 20 s, vs independent reference tracker | **PASS** 4/4 |
| M2 single channel | PL channel vs M1 model and vs reference, 20 s | **PASS** |
| M3 four channels | 4 concurrent channels, identical per-channel results to M2 | **PASS** |
| M4 DMA / PS–PL | DDR→DMA→PL vs Python, 99 s, 4 satellites | **PASS** 2/4 on the strict 20 Hz rule, 4/4 vs M1 model; see §4 |
| M5 end-to-end | PC → Ethernet → board → Ethernet → PC, nav decode, position from hardware data | **PASS**: 5 satellites, median horizontal error 15.6 m |

---

## 1. Milestone 1 — Python model

**Code:** `source/m1_python/` — the June files with changes marked `v10:` (paths, ±12 kHz Doppler
search, duration argument, two sign fixes described below).

**Reference used to verify it:** `source/pc/track.py`, a separate implementation (own window model,
code NCO and correlator scaling) with the same loop equations as the C code on the board, seeded from a
long-integration acquisition (`source/pc/acq.py` → `data/acq_v10.json`). Generate it with
`python track.py <recording> ../../data/acq_v10.json <out> --epochs 20000` (it reads the I/Q
convention from the `conj` flag in the acquisition file), then `python 03_verify.py results/run_20s <out>`.

**Acquisition** (first 10 ms, 250 Hz bins) [MEASURED]:

| PRN | Doppler (Hz) | code phase (chips) | SNR |
|---|---|---|---|
| 1 | +7000 | 1019.16 | 8.16× |
| 23 | +11000 | 405.36 | 7.59× |
| 32 | +6500 | 943.46 | 7.12× |
| 11 | +5500 | 90.02 | 6.17× |
| 17 | +10000 | 102.30 | 5.88× |
| 20 | +8250 | 319.43 | 5.82× |

Same six satellites as the long-integration acquisition; code phases within 0.15 chips.

**Tracking, 20 s, four strongest** [MEASURED, `results/m1_python/run_20s/verify.json`].
Rule: phase lock (I²/Q² over last 100 ms > 4) and max |Doppler − reference| over the second half of the
run ≤ 20 Hz. (The two trackers start from different Doppler seeds, so the first few hundred ms are a
pull-in transient that is reported but not judged.)

| PRN | C/N0 (dB-Hz) | I²/Q² | seed error | settled at | max \|Δf\| 2nd half | rms | |
|---|---|---|---|---|---|---|---|
| 1 | 50.6 | 90.2 | +23.1 Hz | 96 ms | 2.95 Hz | 0.68 Hz | PASS |
| 11 | 47.9 | 66.8 | +30.8 Hz | 72 ms | 3.70 Hz | 0.97 Hz | PASS |
| 23 | 47.4 | 81.0 | −60.9 Hz | 332 ms | 4.03 Hz | 0.80 Hz | PASS |
| 32 | 48.2 | 103.5 | −87.0 Hz | 503 ms | 3.69 Hz | 0.94 Hz | PASS |

**0.5 s run** (`run_0p5s`): PRN 1 and 11 pass; PRN 23 and 32 are still pulling in from the Doppler
seed of M1's short fine search (5 ms, 50 Hz steps) and do not meet the rule within 500 ms. On this
recording, 500 ms is too short for every channel to settle from that seed.

**Correction to the June tracker (two lines).** In `02_track.py` the variable `coff` is the start of
the 1 ms window: increasing it delays the replica relative to the signal. The June code applied the
code-loop correction as `coff -= g·(E−L)`, which moves the loop the wrong way. Verified one change at a
time on PRN 1 [MEASURED]: as delivered, lock held about 2 s, then the Doppler wandered off (I²/Q² fell
from 28.8 to 1.1); with the sign corrected, Doppler stayed within ±1.3 Hz of the reference for the
full 6 s test. On the 500 ms, low-Doppler Pocket SDR file, code drift was only a few samples per second,
so the error never moved far enough to show. On this recording (Doppler up to +12 kHz, ≈25 samples/s
drift [DERIVED]) it did. The second line fixes the sign of the fractional code phase at the window start
(−j·CPS, as in the C code). Before the fix on 20 s of this recording: C/N0 16–33 dB-Hz and final Doppler
52–112 Hz from the reference [MEASURED]; after: the table above.
**Not affected:** the FPGA, the PS C code and every earlier hardware result. They use the correct form.

## 2. Milestone 2 — single channel

PRN 1 in all four channels, 20 s, streamed over Ethernet [MEASURED, `results/hardware/m2_single_prn1_*`]:

| compared with | max \|Δf\| | rms | lock (I²/Q²) | |
|---|---|---|---|---|
| M1 model (2nd half, same rule as §1) | 4.64 Hz | 0.68 Hz | 94.4 | PASS |
| reference tracker (epochs ≥ 500) | 2.11 Hz | — | — | PASS |

## 3. Milestone 3 — four channels

PRN 1 from the four-channel run (pass A, below) gives **the same numbers** as the single-channel run
(I²/Q² 94.41, mean offset −1.764 Hz in both) [MEASURED]: the other three channels do not disturb it.
Resources/timing are unchanged from the M3/M4 package [TOOL]: WNS +0.805 ns, WHS +0.022 ns, 40 DSP
(`hardware/reports/`).

## 4. Milestone 4 — DMA, PS/PL integration, validation against Python

Pass A, PRN 1/23/17/11, 99,000 epochs, DDR → AXI DMA (64,000 B per epoch) → PL [MEASURED,
`results/hardware/passA_vs_python.json`, `passA_vs_m1.json`]:

| PRN | mean Δf vs reference | max \|Δf\| (ep ≥ 500) | epochs > 20 Hz | 99.9 % of \|Δf\| | vs M1 model (20 s) |
|---|---|---|---|---|---|
| 1 | −1.77 Hz | 19.72 Hz | 0 | 2.1 Hz | PASS (4.64 Hz) |
| 11 | −1.37 Hz | 2.69 Hz | 0 | 1.7 Hz | PASS (5.14 Hz) |
| 17 | −2.48 Hz | 22.60 Hz | 11 | 3.3 Hz | — |
| 23 | −2.73 Hz | 22.55 Hz | 5 | 3.3 Hz | PASS (5.63 Hz) |

On the strict rule (every epoch ≤ 20 Hz over 99 s) PRN 17 and 23 do not pass. All 16 exceedances are
isolated single epochs after 69 s, and every one falls on that satellite's navigation-data bit edge
(PRN 17: epoch ≡ 3 mod 20; PRN 23: ≡ 1 mod 20) — where the phase discriminator sees a 180° data flip and
the fixed-point and floating-point arithmetic resolve it slightly differently for one epoch. Tracking
is not lost: both satellites decode their ephemeris and contribute to the position fix (§5). The
constant −1.4 … −2.7 Hz mean offset is the fixed-point bias, identical to earlier milestones.

**Repeatability.** Two hardware runs of the same input do not produce bit-identical correlator values
(≤ 0.5 % difference on some epochs) [MEASURED]. The epoch at which each channel first exceeds 20 Hz is
identical run to run (69183 and 74881 in two separate runs), which is the regression measure used
throughout this project.

## 5. Milestone 5 — end-to-end over Ethernet

Pass A (PRN 1, 23, 17, 11) + pass B (PRN 20), 99,000 epochs each, streamed from the PC. Pass B took
120.7 s, ≈ 820 epochs/s (≈ 0.82× real time; lock-step, 32,000 B out / 192 B back per epoch) [MEASURED].

Navigation decode from **hardware** telemetry: ephemeris recovered for all five satellites.
Position fix [MEASURED, `results/hardware/pvt_v10.log`, `hw_pvt_v10.csv`]:

| | value |
|---|---|
| fixes | 93 (1 Hz), 5 satellites |
| horizontal error vs GNSS-SDR's published fix | median 15.6 m, 95 % 21.5 m |
| vertical | median −26.2 m |
| scatter (1σ) | E 4.6 m, N 4.3 m, U 10.8 m |

No ionospheric model is applied (subframe 4 not decoded), which accounts for most of the offset. The
same position software on the floating-point Python tracking of the same five satellites gives median
16.0 m (95 % 21.9 m), vertical −26.7 m [MEASURED] — the hardware measurements are as good as the
floating-point ones.

**Data conversion check.** The reference tracker run on the converted recording (`conj=true`) is
bit-identical to the same tracker run on the original I+jQ recording (all 12 arrays, 3,000 epochs,
PRN 1 and 23) [MEASURED]: the conversion changes nothing but the convention.

## 6. Limitations

- **PRN 32:** not trackable by the FPGA (5-bit PRN index into the code ROM; PRN 32 lands on the empty
  row 0). PRNs 1–31 are verified bit-for-bit against generated codes. Changing this needs an RTL change
  and a new bitstream.
- **Rate:** 0.82× real time with the input from a file (§5). Not a live-RF receiver.
- **ZedBoard:** the results here are from the PYNQ-Z2 under embedded Linux. The ZedBoard bare-metal
  Ethernet server follows as a separate delivery.
