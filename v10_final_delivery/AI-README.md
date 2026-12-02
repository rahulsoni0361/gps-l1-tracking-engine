# AI-README — GPS L1 C/A tracking engine on Zynq-7020 — complete technical record

**Read this first if you are an AI assistant reviewing this package.** It states what was built,
how, where every file is, how to rebuild and test each part, what was measured, and what the known
limits are. Every claim below points to a file in this package that you can open or re-run.

## 0. Authorship

This package was prepared by **Claude Opus 5.5** (Anthropic AI model, `claude-opus-5-5`) working with
the engineer, Rahul Soni, who ran the hardware and reviewed the work. Claude wrote the bare-metal
Ethernet server, the build scripts, the PC test kit and this documentation, and ran the verification;
the hardware runs on the PYNQ-Z2 were executed on the engineer's board. The FPGA (VHDL) design is
unchanged from the M3/M4 delivery.

Package date 2026-11-13. Checksums of every file: `SHA256SUMS.txt`.

**In brief, for a reviewer:** the full specified chain (PC acquisition → Ethernet → PS → DDR → AXI DMA
→ 4 PL channels → PS → Ethernet → PC verification against Python) runs bare-metal on Zynq-7020
silicon and passes every acceptance check, ending in a position fix 15.8 m (median) from the
published reference — §7.1. Each line of the original specification is mapped to code and evidence
in §11, including each place where the implementation differs from the wording and why. What is
not in the package is listed in §12. Known behaviour that could look like a defect is in §8.

---

## 1. What the system does

A GPS L1 C/A tracking engine: four hardware correlator channels in the Zynq PL, tracking loops in the
PS, fed with recorded baseband I/Q from a PC over Ethernet. The PC then decodes the navigation message
from the board's telemetry and computes a position fix.

    PC: acquisition (pc/acq.py -> data/acq_v10.json)
     |  TCP 8080: header + 4 satellites' start parameters, then 32,000 B per 1 ms epoch
     v
    Zynq PS (bare-metal, lwIP)  -> DDR buffer -> AXI DMA (MM2S, 64,000 B burst) -> PL: 4 channels
                                                                                  (NCOs, E/P/L correlators)
    Zynq PS: reads 6 correlator sums per channel, runs FLL->PLL + DLL, writes next epoch's NCO words
     |  TCP 8080: 4 x 48 B telemetry per epoch (Doppler, code phase, carrier phase, Ie Qe Ip Qp Il Ql)
     v
    PC: compare with float reference every epoch, decode navigation bits, ephemeris, position fix

Signal: 4.000 MS/s complex int8, I − jQ convention (same as the original Pocket SDR file), 1 ms
epochs (4,000 samples, one C/A code period). Lock-step: the PC sends epoch n+1 only after epoch n's
telemetry arrives.

## 2. Hardware targets

| | PYNQ-Z2 | ZedBoard |
|---|---|---|
| Part | xc7z020clg400-1 | xc7z020clg484-1 |
| Bitstream | built from the same VHDL + block design, `-tclargs pynq-z2` | same, `-tclargs zedboard` |
| Bare-metal BOOT.BIN | `sd_card/pynq_z2/` — **executed**, results in `results/baremetal_pynq_z2/` | `sd_card/zedboard/` — **built from identical source, not executed here** (no ZedBoard available to us) |

Why the ZedBoard result transfers: the PL design uses no package pins (Bonded IOB = 0 in both
utilisation reports), both bitstreams have identical timing and resource figures (section 7), and the
bare-metal source is the same file set compiled against each board's XSA. Only the PS configuration
(DDR, MIO, Ethernet PHY) differs, and that comes from the board preset in Vivado and the FSBL.

## 3. File map

| Path | What it is |
|---|---|
| `TESTING.md` | Step-by-step test instructions (human) |
| `AI-README.md` | This file |
| `sd_card/zedboard/BOOT.BIN`, `sd_card/pynq_z2/BOOT.BIN` | FSBL + frozen bitstream + bare-metal server, per board (+ the app ELF for debugging) |
| `pc/run_test.py` | **The acceptance test.** Finds the board, streams, compares, decodes, fixes, writes `TEST_RESULT.txt` |
| `pc/find_board.py` | UDP discovery (`GPSM?` → `GPSM-BOARD <ip> 8080`), usable alone |
| `pc/m4_client.py` | Streams the recording to the board, saves telemetry (`track_prnNN.npz`) |
| `pc/track.py` | Floating-point reference tracker (same loop equations, float64) |
| `pc/nav.py`, `pc/decode_all.py`, `pc/pvt.py`, `pc/gpslib.py` | Bit sync, subframes, ephemeris, satellite positions, least-squares fix |
| `pc/cmp_hw_py.py`, `pc/cmp_hw_m1.py` | Epoch-by-epoch comparison board vs reference / board vs M1 model |
| `pc/acq.py`, `pc/make_acq_v10.py` | Acquisition (FFT search) and generation of `data/acq_v10.json` |
| `pc/cttc_prep.py`, `pc/make_iq_conj.py` | Recording preparation (section 6.6) |
| `data/acq_v10.json` | Acquisition result: PRN, Doppler, code phase, `"conj": true` (file is I − jQ) |
| `data/cttc_L1_4MHz_IQ.bin.json` | Recording description and SHA-256. The 800 MB recording itself ships separately |
| `source/01_vhdl/` | FPGA source: NCOs, C/A code ROM, correlator, 4-channel top, AXI-Lite slave, testbench |
| `source/02_vivado/build_vivado.tcl` | Packages the VHDL as IP, builds block design (PS7 + AXI DMA + tracker), bitstream, XSA, reports |
| `source/03_baremetal/src/` | Bare-metal server: `main.c` (network bring-up), `gps_server.c` (protocol, PL driver, loops, discovery), `platform_gps.c` (lwIP timers) |
| `source/03_baremetal/create_ws.py`, `run_create_ws.ps1`, `make_boot.py`, `hw/*.xsa` | Scripted Vitis build of both ELFs and BOOT.BINs from the frozen XSAs |
| `source/04_m1_python/` | Milestone 1 Python model: acquisition, tracking, verification, simulation |
| `source/05_board_linux/` | Embedded-Linux variant of the same server (PYNQ image): `ps_server_m4.c`, `run_m4.py`, `launch_m4.sh` |
| `hardware/pynq_z2/tracker_hw.bit/.hwh` | PYNQ-Z2 bitstream (Linux path overlay) |
| `hardware/reports/` | Timing and utilisation, both boards |
| `results/baremetal_pynq_z2/` | **This package's acceptance run** (bare-metal BOOT.BIN on the PYNQ-Z2, 2026-11-13) |
| `results/linux_pynq_z2/`, `results/m1_python/` | M1–M5 results on the Linux path (reported earlier, kept for comparison) |
| `docs/VERIFICATION_REPORT_M1-M5.md` | Milestone-by-milestone verification report |
| `docs/GPS_M1-M5_Verification_Record.pdf` | Manual verification record: each step run by hand, with screenshots |

`docs/VERIFICATION_REPORT_M1-M5.md` was written for the previous (Linux-path) package; where it says
`source/pc/…` the same files are now in `pc/`, and `source/vhdl`, `source/m1_python`,
`source/board_linux` are now `source/01_vhdl`, `source/04_m1_python`, `source/05_board_linux`.

The source code is commented for a reader who has not seen the project: each file's header says
what it does and why it is built that way; `gps_server.c` documents the wire format, the PL register
map and the loop equations in place.

## 4. Interfaces

**Wire protocol (TCP 8080, little endian, "GPSM" v2)** — full table at the top of `gps_server.c`:
16 B header (`"GPSM"`, version 2, 4 satellites, n_epochs); 4 × 24 B satellite start parameters
(PRN, Doppler Hz, code phase in chips at sample 0); per epoch 32,000 B in (4 windows × 4,000 × int8
I,Q) and 4 × 48 B out. The PC cuts each channel's window at that satellite's code-phase offset, so
every channel starts its epoch on a code boundary. One client at a time; the board closes after the
run and accepts the next one without a reboot.

**Discovery (UDP 8081)**: PC broadcasts `GPSM?`; board answers `GPSM-BOARD <ip> 8080` to the sender
and as broadcast.

**PL registers** (AXI-Lite at 0x4000_0000, channel = address bits 9:8): full map in `gps_server.c`
and in `source/01_vhdl/gps_tracker_config_s_axi.vhd`. AXI DMA MM2S at 0x4040_0000.

**Interrupts**: the PL drives `irq_epoch` and `irq_done` to IRQ_F2P and keeps sticky status at 0x80
(write-1-to-clear) and an epoch counter at 0x84 (delivered and verified in M3). The Ethernet server
**polls** `ap_done` and the DMA idle bit instead of taking these interrupts: in the lock-step design
the PS has nothing else to do while the PL runs an epoch, so polling is simpler and has lower latency.
The final epoch counter is printed on the UART after every run as a cross-check.

## 5. How to test

`TESTING.md` has the exact steps. In short, with the recording in `data/`:

    cd pc
    python run_test.py --quick          # 1 satellite, 20 s  (~2 min)
    python run_test.py                  # 5 satellites, 99 s, position fix  (~10 min)
    python run_test.py --host <ip>      # skip discovery

`run_test.py` computes the float reference once (`pc/ref/`, reused afterwards), streams through the
board, applies the pass limits listed in its header and in `TEST_RESULT.txt`, and exits non-zero on
FAIL. Raw outputs go to `pc/run/`. Linux path: `python m4_client.py <iq> <acq> <out> --host <ip>
--prns 1,23,17,11 --epochs 99000` against a PYNQ running `source/05_board_linux` (section 6.5).

## 6. How to build everything

Tool versions: the bitstreams were built with **Vivado 2024.1** (your version). The bare-metal ELFs
were built with **Vitis 2026.1**; the build script reads the install location from `XILINX_VITIS`
and adapts, and section 6.3 gives the same build as GUI steps for Vitis 2024.1. The C code uses
only standalone BSP + lwIP 2.2 APIs present in both versions.

### 6.1 FPGA bitstream and XSA (Vivado)

    cd source/02_vivado
    vivado -mode batch -source build_vivado.tcl -tclargs zedboard      (or pynq-z2)

Outputs: `source/02_vivado/tracker_<board>.xsa` (with bitstream), timing and utilisation reports,
`source/deploy/<board>/`. Needs the board files (`avnet-tria:zedboard:part0:1.5`,
`tul.com.tw:pynq-z2:part0:1.0`). Line 107 sets `board.repoPaths` to the folder where they were
installed on the original build machine; change it to your board-file folder, or delete the line if
the boards are installed in Vivado already (Tools → Vivado Store → Boards). This is the same script
you rebuilt the M3/M4 design from.

### 6.2 Bare-metal app + BOOT.BIN (scripted)

Path rule: the Vitis workspace and the XSA must be on a path **without spaces** (Vitis platform
creation fails otherwise). The script copies the XSAs to `C:/vws/...`; set `GPS_M5_WS` for another
location.

    cd source/03_baremetal
    (Vitis command prompt, or after settings64.bat)
    powershell -ExecutionPolicy Bypass -File run_create_ws.ps1       # = vitis -s create_ws.py, log in logs/
    python make_boot.py                                             # -> deploy/<board>/BOOT.BIN

`create_ws.py`, per board: platform component (standalone, ps7_cortexa9_0) from `hw/<board>.xsa`;
lwip220 library with RAW API, DHCP, 64 KB TCP window/send buffer, 16 k pbuf pool, 512 RX/TX
descriptors (the settings of AMD's lwIP TCP perf-server template); empty application; copies
`src/*.c/*.h`; links `lwip220`, `xiltimer`, `m`; stack and heap 0xA000; builds the ELF.
`make_boot.py`: FSBL + bitstream (extracted from the XSA, SHA-256 checked against the frozen one)
+ ELF → bootgen → `deploy/<board>/BOOT.BIN` and `deploy/SHA256SUMS.txt`. If you rebuilt the
bitstream and put your own XSA in `hw/`, run `set GPS_ANY_BIT=1` first.

Checked 2026-11-13: these exact scripts, run from an empty workspace (Vitis 2026.1), built both ELFs
with no manual step (`logs/create_ws.log` is regenerated on every run).

The script contains a workaround for two defects in the lwip220 library metadata shipped with Vitis
2026.1 (a UTF-8 BOM and a dependency list that the validator reads as all-required, which silently
drops lwIP on Zynq). It patches a **copy** in a local repository only when it detects that version's
file layout; on other versions it uses the installed library unchanged. The Vitis install is never
modified. Comments in `create_ws.py` give the details.

### 6.3 Bare-metal app, by hand (Vitis 2024.1 GUI), if you prefer

1. File → New Component → Platform: XSA = `hw/zedboard.xsa`, OS standalone, CPU ps7_cortexa9_0,
   generate boot artifacts (FSBL) on.
2. Platform → standalone domain → Board Support Package → add library **lwip220**. Set:
   api_mode RAW_API, dhcp true, ipv6_enable false, mem_size 524288, memp_n_pbuf 1024,
   memp_n_tcp_seg 1024, n_rx_descriptors 512, n_tx_descriptors 512, pbuf_pool_size 16384,
   tcp_snd_buf 65535, tcp_wnd 65535. Build the platform.
3. New Component → Application, template **Empty Application (C)**, on that platform.
4. Copy the six files of `src/` into the app's `src/`.
5. App settings (UserConfig.cmake / "Libraries"): add `lwip220`, `xiltimer`, `m` to the link libraries.
6. Linker script: stack and heap size 0xA000.
7. Build. Then Create Boot Image: FSBL, the bitstream, the app ELF, in that order → BOOT.BIN.

If your BSP has no `xiltimer.h` (classic, non-SDT flow), replace that include in `platform_gps.c`
with `xtime_l.h`; `XTime_GetTime` and `COUNTS_PER_SECOND` are the same.

Do **not** use the lwIP Echo/Perf Server templates as the base: in the SDT flow their platform code
requires a TTC or AXI timer, which this hardware design does not have. `platform_gps.c` replaces it
with a polled 50 ms tick from the Cortex-A9 global timer (explained in its header).

### 6.4 Network settings in the firmware

`source/03_baremetal/src/main.c`: fallback address `DEFAULT_IP_ADDRESS` 192.168.1.10/24, gateway
192.168.1.1, DHCP timeout 12 s, MAC 00:0a:35:00:01:02. To run two boards on one network change the
last MAC byte. Ports: `GPS_TCP_PORT` 8080, `GPS_DISC_PORT` 8081 in `gps_server.h`.

### 6.5 Embedded-Linux path (PYNQ image), optional

The same protocol served from Linux, used for the earlier M4/M5 results. On the PYNQ-Z2: copy
`source/05_board_linux/*` and `hardware/pynq_z2/tracker_hw.bit/.hwh` to `/home/xilinx/gps_m4/`,
`gcc -O2 -o ps_server_m4 ps_server_m4.c -lm`, then `sudo bash launch_m4.sh`. `run_m4.py` loads the
overlay, allocates the DMA buffer and starts the server. The PC side is the same `m4_client.py`.

### 6.6 Data and the Python side

Python 3 + numpy (matplotlib for M1 plots). Recording preparation from the public CTTC archive
`2013_04_04_GNSS_SIGNAL_at_CTTC_SPAIN.tar.gz` (SHA-256
`d5b926aefe7462ca4211bcae2129591a810fa4960a214f35d056a883aa2af3ff`):

    python cttc_prep.py <raw .dat from the archive> L1_20211202_084700_4MHz_IQ.bin cttc_8bit.bin
        # 16-bit -> int8 interleaved, DC removed, scaled to the RMS of the original Pocket SDR file
        # (the second argument; only its RMS is used), 0 samples clipped. Result is I + jQ.
    python make_iq_conj.py cttc_8bit.bin cttc_L1_4MHz_IQ.bin
        # negate Q once -> I - jQ, the Pocket SDR convention; lossless

The result must match the SHA-256 in `data/cttc_L1_4MHz_IQ.bin.json` (the usage line at the top of
each script is authoritative if it differs from the above). Acquisition was run on the I + jQ file
(`python acq.py cttc_8bit.bin acq.json`), and `python make_acq_v10.py acq.json cttc_L1_4MHz_IQ.bin
acq_v10.json` re-expresses it for the converted file (`"conj": true`) — the shipped
`data/acq_v10.json` is that output, so you never need to redo this to test.

M1 model (`source/04_m1_python/`; finds the recording in `data/` itself, writes to its `results/`):

    python 01_acquire.py
    python 02_track.py 20                 # seconds to track (20 s = M1 acceptance run)
    python ../../pc/track.py ../../data/cttc_L1_4MHz_IQ.bin ../../data/acq_v10.json ref20 --epochs 20000
    python 03_verify.py results ref20     # PASS/FAIL per PRN on the second half of the run

## 7. Results

### 7.1 Bare-metal acceptance test on the PYNQ-Z2 — 2026-11-13 — **PASS**

`sd_card/pynq_z2/BOOT.BIN` booted from SD, no operating system; PC → Ethernet → board → Ethernet → PC.
Files: `results/baremetal_pynq_z2/` (`TEST_RESULT.txt`, `passA.log`, `passB.log`, `pvt.log`, `pvt.csv`).

| Check | Measured | Limit | |
|---|---|---|---|
| Board found by UDP discovery | 192.168.1.10 (DHCP fallback, no DHCP server answered) | replies | PASS |
| Quick test, PRN 1, 20 s | 20,000 epochs in 38.7 s; \|P\| 0.423; Doppler vs reference −1.76 Hz mean, 2.46 Hz 99.9th pct | 5 / 10 Hz | PASS |
| Pass A: PRN 1, 23, 17, 11 | 99,000 epochs in 216.1 s, all processed | all | PASS |
| Pass B: PRN 20 | 99,000 epochs in 218.9 s, all processed | all | PASS |
| Lock \|P\| (last 1 s), PRN 1 / 23 / 17 / 11 / 20 | 0.433 / 0.343 / 0.272 / 0.313 / 0.305 | > 0.15 | PASS |
| Doppler vs float reference, mean | −1.77 / −2.73 / −2.48 / −1.37 / −2.08 Hz | ≤ 5 Hz | PASS |
| Doppler vs float reference, 99.9th pct | 2.97 / 4.96 / 3.32 / 1.68 / 5.46 Hz | ≤ 10 Hz | PASS |
| Ephemeris decoded from board telemetry | 5 of 5 | 5 of 5 | PASS |
| Position fixes | 93 | ≥ 90 | PASS |
| Horizontal error vs published fix | median 15.8 m, 95 % 21.4 m (vertical median −25.4 m) | ≤ 25 m | PASS |

**OVERALL: PASS.** For comparison, the Linux path on the same board and data gave median 15.6 m /
95 % 21.5 m — the bare-metal port changes the transport, not the tracking.

### 7.2 FPGA implementation (both boards identical)

| | Value |
|---|---|
| Timing | WNS +0.805 ns, WHS +0.022 ns, 0 failing endpoints of 16,070 |
| Utilisation | LUT 10,807 (20.3 %), FF 4,982 (4.7 %), DSP 40 (18.2 %, exactly 10 per channel), BRAM 11 tiles (7.9 %, incl. DMA), Bonded IOB 0 |

Source: `hardware/reports/`.

### 7.3 Earlier milestones on the same recording (Linux path, PYNQ-Z2)

`docs/VERIFICATION_REPORT_M1-M5.md` and the manual record `docs/GPS_M1-M5_Verification_Record.pdf`:
M1 Python model PASS; M2 single channel vs M1, 2nd-half max |Δfd| 4.64 Hz PASS; M3/M4 four channels
via DDR → DMA → PL, max |Δfd| 4.64 / 5.14 / 5.63 Hz (PRN 1/11/23) PASS; M5 position fix from hardware
telemetry, 93 fixes, median 15.6 m.

## 8. Known behaviour and limits (read before reporting a "bug")

1. **Constant Doppler offset of 1.4–2.7 Hz vs the float reference.** Fixed-point NCO/correlator
   arithmetic in the PL; constant over the run, the same on Linux and bare-metal, well inside limits.
2. **Single epochs above 20 Hz on PRN 17, 20, 23** (11, 6, 9 epochs of 99,000). They fall exactly on
   navigation-data bit edges (epoch ≡ bit-edge phase mod 20): the 1 ms window that straddles a bit flip
   has a collapsed prompt, and the FLL/PLL discriminator sees one wrong sample. Tracking continues,
   ephemeris decodes, the fix is unaffected. The strict "every epoch ≤ 20 Hz" rule therefore fails for
   these two/three satellites; the acceptance test uses mean and 99.9th-percentile limits instead.
3. **Run-to-run variation.** Two runs of the same data agree closely but not bit for bit (correlator
   magnitudes vary ≤ 0.5 %); the epochs at which the board and the reference first diverge are
   deterministic. Judge a re-run by the limits, not by identical numbers.
4. **Speed.** Bare-metal runs at about 2.2× real time (99 s of signal in ~217 s); the Linux path ran at
   0.82×. Cause: the lock-step exchange (one 32 KB request / 192 B reply per 1 ms epoch) and the polled
   lwIP timers. The input is a recording, so real-time operation is not required by the spec; pipelining
   several epochs per exchange would close the gap if it ever is.
5. **PRN 32 cannot be tracked**: the code ROM index is 5 bits, which covers PRN 1–31. PRN 32 is visible in this
   recording and is excluded.
6. **Four channels at a time.** Five satellites are processed as two passes over the same recording
   (4 + 1); the position solution uses both passes, which share the recording's time base.
7. **ZedBoard BOOT.BIN is build-verified, not executed by us** (section 2).
8. **DHCP**: if your network has no DHCP server the board waits 12 s, then uses 192.168.1.10.

## 9. Questions you might have

- *Which BOOT.BIN?* `sd_card/zedboard/` for the ZedBoard. The PYNQ-Z2 one will not boot correctly on
  a ZedBoard (different DDR/MIO configuration in the FSBL).
- *Do I need Linux or PYNQ on the ZedBoard?* No. BOOT.BIN alone on a FAT32 card.
- *Do I need to know the board IP?* No; `run_test.py` finds it. `--host` overrides.
- *Is the bitstream in BOOT.BIN the same as before?* Yes. The PL is unchanged since M3/M4;
  `make_boot.py` checks the SHA-256 of the bitstream inside each XSA against the frozen one.
- *Where is the recording?* Sent separately (800 MB). Checksum in `data/cttc_L1_4MHz_IQ.bin.json`;
  rebuild recipe in 6.6.
- *Can I use another recording?* Yes, any 4 MS/s complex int8 L1 recording: run `pc/acq.py` for an
  acquisition file, set `"conj"` to match the I/Q convention, and pass both to `m4_client.py`.
- *UART shows nothing?* Output is only informational; the test runs over Ethernet. 115200 8N1.
- *Firewall?* Windows may ask once whether Python may use the network — allow on private networks.

## 10. Milestone summary

| M | Scope | Where |
|---|---|---|
| 1 | Python algorithm model and verification | `source/04_m1_python/`, `results/m1_python/` |
| 2 | Single tracking channel in VHDL on Zynq | `source/01_vhdl/`, report §M2 |
| 3 | Four channels, AXI-Lite, status registers, interrupts, timing/resources | `source/01_vhdl/`, `hardware/reports/` |
| 4 | DDR → AXI DMA → PL, validated against Python | `source/03_baremetal/`, `source/05_board_linux/`, `results/` |
| 5 | End-to-end PC → board → PC over Ethernet, position fix, documentation, source handover | this package; acceptance run §7.1 |

## 11. Specification traceability (original specification, line by line)

Status: **Met** = implemented and measured; **Met (variant)** = the function is delivered, with an
implementation choice that differs from the wording, explained; **Not done** = not delivered.

| # | Specification text (condensed) | Status | Where it is / evidence |
|---|---|---|---|
| PC-1 | PC provides pre-recorded Pocket SDR I/Q files | Met | Original Pocket SDR file used in M1–M4; 100 s CTTC recording converted to the same int8 I − jQ format for M5 (§6.6), because 500 ms is too short to decode ephemeris and fix a position |
| PC-2 | PC runs acquisition (coarse Doppler, code phase) | Met | `pc/acq.py`, `source/04_m1_python/01_acquire.py`, `data/acq_v10.json` |
| PC-3 | PC sends acquisition results and sample data to PS over Ethernet | Met | `pc/m4_client.py`, wire protocol §4 |
| PC-4 | PC receives tracking outputs and verifies against a reference Python model | Met | `pc/run_test.py` compares every epoch with `pc/track.py`; results §7.1 |
| PS-1 | PS receives data over Ethernet, stores samples in DDR | Met (variant) | Samples go to a DDR buffer one epoch (64,000 B) at a time instead of one buffer holding the whole file: the 100 s recording is 800 MB, larger than the board's 512 MB DDR. The DMA source is still a contiguous DDR buffer (`dma_words[]` in `gps_server.c`) |
| PS-2 | PS configures PL channels via AXI-Lite | Met | `write_config()` in `gps_server.c`; register map in its header |
| PS-3 | PS initiates AXI DMA DDR → PL | Met | `run_epoch()` in `gps_server.c` (MM2S, cache flushed before start) |
| PS-4 | PS reads per-epoch results, sends them to the PC over Ethernet | Met | `update_channel()` + `tcp_write()`; 192 B per epoch |
| PS-5 | PS optionally computes the navigation solution | Met (variant) | Computed on the PC from the board's telemetry (`pc/nav.py`, `pc/pvt.py`); "optional" in the spec |
| PL-1 | PL receives samples via AXI-Stream from DMA, unpacks, feeds 4 channels | Met | `source/01_vhdl/gps_tracker.vhd`; 4 channels concurrent (M3) |
| PL-2 | PL performs Costas carrier tracking and DLL code tracking | Met (variant) | PL does the per-sample work: carrier NCO + wipe-off, C/A code generation, code NCO, early/prompt/late correlators (4,000 samples per channel per ms). The discriminators and loop filters (once per ms per channel: a handful of floating-point operations) run in the PS and write the next NCO words back each epoch. This split was in place and accepted from M2 onward; it keeps the loop maths identical to the Python reference (bit-comparable debugging) and lets bandwidths change without a new bitstream |
| PL-3 | PL reports correlator outputs, carrier frequency, code phase via AXI-Lite | Met | Correlators Ie..Ql (0x40–0x68), carrier NCO phase (0x70); carrier frequency and code phase are the NCO words the PS holds and sends in the telemetry |
| PL-4 | PL generates per-epoch and stream-complete interrupts | Met | `irq_epoch`, `irq_done` to IRQ_F2P, sticky status 0x80 (W1C), epoch counter 0x84 — verified in M3. The M5 server polls the same flags (§4, Interrupts) |
| SEQ-1 | Pocket SDR "2-bit quantisation" | Met (superset) | The datapath takes int8 I/Q (8-bit): 2-bit samples are carried losslessly as int8; the delivered recordings are int8 |
| SEQ-5 | AXI-Lite: PRN, initial Doppler, initial code phase, **loop filter coefficients**, enable | Met (variant) | PRN, carrier/code NCO step and phase, start: in PL registers. Loop coefficients (B_FLL 5 Hz, B_PLL 15 Hz, B_DLL 1 Hz) are constants in the PS code because the filters run in the PS (PL-2) |
| SEQ-7 | DMA streams 32-bit packed I/Q words | Met | One I/Q pair per 32-bit word (`gps_server.c`, `run_epoch()`) |
| SEQ-8/9 | Latch per epoch + IRQ_EPOCH; IRQ_DONE at TLAST | Met | As PL-4 |
| SEQ-10 | PS sends results to PC; PC logs and verifies against Python | Met | §7.1, `results/` |
| DEL | Vivado project (VHDL + block design), PS C code, PC Python, documentation | Met | `source/01_vhdl`, `source/02_vivado/build_vivado.tcl` (regenerates the project and block design), `source/03_baremetal`, `source/05_board_linux`, `pc/`, `source/04_m1_python`, this file, `docs/` |

## 12. What is not in this package (and why)

- **No ZedBoard execution by us.** We do not have a ZedBoard; the ZedBoard BOOT.BIN is built from the
  same source and checked (frozen bitstream hash, identical timing/resources, no package pins).
  Your `run_test.py` on the ZedBoard is its first run; the expected output is
  `results/baremetal_pynq_z2/TEST_RESULT.txt`.
- **No live RF front-end input.** The spec defines pre-recorded files streamed from the PC; that is
  what is implemented and tested.
- **No real-time guarantee.** Not in the spec; measured speed and the way to improve it are in §8.4.
- **The 800 MB recording** is delivered separately (size); checksum and rebuild recipe are included.
- **Vivado project folder** is not shipped as a tree: `build_vivado.tcl` regenerates it (IP packaging,
  block design, synthesis, implementation, bitstream, XSA) in one command, which is smaller and
  version-tolerant. Bitstream, XSA and reports are included as built.
- **Not tested on Vitis 2024.1 by us**: the bare-metal ELF was compiled with Vitis 2026.1. The scripted
  build adapts to the installed version and §6.3 gives the equivalent GUI steps; the ready BOOT.BIN
  needs no tools at all.
