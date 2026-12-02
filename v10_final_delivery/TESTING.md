# GPS L1 C/A tracker — final package — what to do

This is the complete handover package: FPGA source, the bare-metal Ethernet server for your ZedBoard
(source and ready-to-boot binary), the PC software, and every result. Follow the steps below; the test
writes one file, `pc\TEST_RESULT.txt`, that says PASS or FAIL per check with the measured value.

`AI-README.md` is the full technical documentation (design, how to rebuild everything, results,
limitations). If you give this package to an AI assistant, point it at `AI-README.md` first.

---

## Already tested: bare-metal on the PYNQ-Z2, 2026-11-13 — PASS

The same bare-metal server (`sd_card\pynq_z2\BOOT.BIN`, built from the identical source as the
ZedBoard file) was booted from SD on a PYNQ-Z2 with no operating system and run with exactly the
commands below. Full output: `results\baremetal_pynq_z2\TEST_RESULT.txt`.

| Check | Result |
|---|---|
| Board found on the network by itself | yes, 192.168.1.10 |
| Quick test (PRN 1, 20 s) | PASS — Doppler within 1.76 Hz (mean) of the reference |
| Full test: 5 satellites x 99 s, every epoch processed | PASS — 2 x 99,000 epochs |
| Tracking lock on all 5 satellites | PASS — \|P\| 0.27 to 0.43 (no lock would be ~0.04) |
| Doppler vs floating-point reference | PASS — mean 1.4–2.7 Hz, 99.9 % of epochs within 5.5 Hz |
| Navigation message decoded from the board's output | PASS — 5 of 5 satellites |
| Position fixes from the board's measurements | PASS — 93 fixes, median 15.8 m from the published position |

**OVERALL: PASS.** This matches the Linux-path result you already have (15.6 m), so moving from
Linux to bare-metal changed the transport, not the tracking. The ZedBoard BOOT.BIN is built from
the same source and the same frozen bitstream; your run of the steps below is its first execution
on a ZedBoard.

## What you need

- ZedBoard, a microSD card (FAT32), an Ethernet cable, the board's USB-UART cable (optional)
- the PC and the board on the same network (a normal router), or one cable directly between them
- Python 3 with numpy on the PC: `python -m pip install numpy`
- the recording `cttc_L1_4MHz_IQ.bin` (800,000,000 bytes, sent separately) copied into `data\`

## Step 1 — SD card

Copy `sd_card\zedboard\BOOT.BIN` to the root of the SD card. Nothing else goes on the card.
(`sd_card\pynq_z2\BOOT.BIN` is for a PYNQ-Z2. The two files are not interchangeable.)

## Step 2 — boot

Boot-mode jumpers on SD (as for the earlier milestones), card in, Ethernet in, power on, wait 20 s.

The board asks the router for an address. With no answer within 12 s it uses **192.168.1.10**.
We did this with the PYNQ-Z2 card: it was found by the PC on the first try, at 192.168.1.10 (no DHCP
server answered on our network, so it used the fallback, as designed).
Optional: a terminal at 115200 8N1 on the USB-UART shows the address it got:

    ----- GPS L1 C/A tracker, Milestone 5 bare-metal Ethernet server (lwIP RAW) -----
    MAC     : 00:0a:35:00:01:02 (fixed; a router reservation keeps the IP stable)
    Board IP: 192.168.x.x

You do not need to know the IP: the PC finds the board itself (UDP broadcast on port 8081).

## Step 3 — quick test (about 2 minutes)

Open a command prompt in the `pc` folder:

    python run_test.py --quick

1 satellite, 20 s of signal through the board, every epoch compared with the floating-point
reference. Expected last line: `OVERALL: PASS`

**We ran this on the PYNQ-Z2 bare-metal board. This is the successful output** (yours should look
the same; the IP and the last decimals may differ):

    [PASS] recording present (data/cttc_L1_4MHz_IQ.bin, 800,000,000 bytes)
    [PASS] board found on the network: 192.168.1.10
    ...
    streamed 20000 epochs in 38.7 s
    PRN  1: |P| first1000 0.422  last1000 0.423  fd_final +6996.27
    [PASS] pass_quick: all epochs processed by the board (PRN 1): 20000 epochs in 38.7 s
    [PASS] PRN  1: tracking lock (|P| last 1000 ms): 0.423   (limit: > 0.15)
    [PASS] PRN  1: Doppler vs reference (mean | 99.9th pct): -1.76 Hz | 2.46 Hz   (limit: <= 5 Hz | <= 10 Hz)

    OVERALL: PASS

What this proves: the board booted from SD with no operating system, got an IP address, was found
by the PC, received 20,000 ms of signal over Ethernet, ran it through the FPGA channels via DDR and
DMA, and sent results back that track the satellite within 1.76 Hz of the floating-point model.

## Step 4 — full test (about 10 minutes)

    python run_test.py

5 satellites x 99 s through the board (two passes of 4 + 1 channels), navigation message decoded and
the position computed **from the board's measurements only**. Expected: `OVERALL: PASS`, about 93
position fixes, median horizontal error about 16 m.

**We ran this on the PYNQ-Z2 bare-metal board. This is the successful output** (end of the run):

    [PASS] passA: all epochs processed by the board (PRN 1,23,17,11): 99000 epochs in 216.1 s
    [PASS] passB: all epochs processed by the board (PRN 20): 99000 epochs in 218.9 s
    [PASS] PRN  1 / 23 / 17 / 11 / 20: tracking lock 0.433 / 0.343 / 0.272 / 0.313 / 0.305   (> 0.15)
    [PASS] Doppler vs reference, mean: -1.77 / -2.73 / -2.48 / -1.37 / -2.08 Hz            (<= 5 Hz)
    [PASS] Doppler vs reference, 99.9th pct: 2.97 / 4.96 / 3.32 / 1.68 / 5.46 Hz           (<= 10 Hz)
    satellites with ephemeris + time anchor: [1, 11, 17, 20, 23]
    93 fixes with 5 satellites
    horizontal error vs published GNSS-SDR fix: median 15.8 m  95% 21.4 m
    [PASS] navigation decode: satellites with ephemeris: 5 of 5
    [PASS] position fixes: 93   (limit: >= 90)
    [PASS] median horizontal error vs published fix: 15.8 m (95%: 21.4 m)   (limit: <= 25 m)

    OVERALL: PASS

(The tool prints one line per satellite; condensed here.) What this proves: the complete chain in the
specification — PC acquisition, Ethernet to the PS, DDR, AXI DMA, four PL tracking channels, results
back over Ethernet, verification against the Python model — works end to end on the board, and the
board's measurements are good enough to decode the satellites' navigation data and compute a
position 15.8 m (median) from the published reference position of this recording.

Compare your `pc\TEST_RESULT.txt` with `results\baremetal_pynq_z2\TEST_RESULT.txt` (our run).
Numbers will agree closely, not bit for bit (see "Run-to-run variation" in `AI-README.md`).

## Step 5 — send back

`pc\TEST_RESULT.txt`. If anything fails, also the `pc\run\` folder and the UART text.

---

## If the board is not found

1. Windows may ask whether Python may use the network: choose **Allow** (private networks).
2. Give the address directly (read it on the UART):  `python run_test.py --quick --host 192.168.x.x`
3. No router: one cable PC-to-board, set the PC's Ethernet adapter to 192.168.1.2 / 255.255.255.0,
   then `python run_test.py --quick --host 192.168.1.10`
4. Two boards on one network: both have the same MAC. Change the last MAC byte in
   `source\03_baremetal\src\main.c` and rebuild (`AI-README.md`, section 6.2).

## What the checks mean

| Check | Meaning | Limit |
|---|---|---|
| all epochs processed | the board returned a result for every 1 ms block the PC sent | all |
| tracking lock | prompt correlator magnitude at the end of the run (no lock gives ~0.04) | > 0.15 |
| Doppler vs reference | board vs floating-point model, every epoch | mean ≤ 5 Hz, 99.9 % of epochs ≤ 10 Hz |
| ephemeris | navigation message decoded from the board's telemetry | 5 of 5 satellites |
| position fixes / error | fixes computed, median horizontal error vs the published fix of this recording | ≥ 90, ≤ 25 m |

Expected and harmless: a constant 1.4–2.7 Hz Doppler offset (FPGA fixed-point arithmetic) and a few
single epochs above 20 Hz on PRN 17, 20 and 23 — they fall exactly on navigation-bit boundaries and
do not affect tracking. Both are explained in `AI-README.md` section 8.

## Rebuilding from source

Everything is rebuildable: Vivado (bitstream), Vitis (bare-metal app and BOOT.BIN), Python (all PC
steps). Exact commands are in `AI-README.md` section 6.
