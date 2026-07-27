# GPS Tracker — Multi-Board Native VHDL Delivery (V5)

This is the **multi-board** release of the GPS L1 C/A Baseband Tracking Engine.
It extends V4 with support for building bitstreams targeting **both** the PYNQ-Z2
and the ZedBoard from a single codebase and build script.

## What Changed from V4

| Aspect | V4 | V5 |
|--------|----|----|
| Target board | PYNQ-Z2 only (`clg400`) | PYNQ-Z2 **and** ZedBoard (`clg484`) |
| Build script | Hardcoded part & paths | Board-parameterized, relative paths |
| Deploy output | Single `deploy/` folder | Per-board: `deploy/pynq-z2/` and `deploy/zedboard/` |
| VHDL IP source | Unchanged | Unchanged (board-independent) |
| Python tracking scripts | Unchanged | Unchanged (board-independent) |

## Why the VHDL IP Works on Both Boards

Both the PYNQ-Z2 and ZedBoard use the same Zynq-7000 silicon (`XC7Z020`). The GPS
tracker IP core communicates exclusively through internal AXI buses (AXI-Stream for
sample data, AXI-Lite for configuration/status registers). It does **not** connect to
any board-specific external pins. The only things that differ per board are:

- **FPGA package**: `clg400` (PYNQ-Z2) vs `clg484` (ZedBoard) — different pin-to-pad maps
- **Zynq PS preset**: DDR memory part, UART MIO pins, Ethernet PHY MDIO address, SD card lines

Vivado's `board_part` preset handles all of this automatically when synthesizing.

## Delivery Contents

```
v5_g484-1/
├── src_vhdl/           # VHDL IP core (identical for all boards)
│   ├── gps_tracker.vhd
│   ├── carrier_nco.vhd
│   ├── code_nco.vhd
│   ├── correlator.vhd
│   ├── ca_code_rom.vhd
│   ├── gps_tracker_config_s_axi.vhd
│   ├── gps_tracker_status_s_axi.vhd
│   └── tb_gps_tracker.vhd
├── vivado/
│   └── build_vivado.tcl    # Multi-board build script
├── deploy/                 # Output bitstreams (per-board subdirectories)
│   ├── pynq-z2/            # tracker_hw.bit + tracker_hw.hwh (after build)
│   └── zedboard/           # tracker_hw.bit + tracker_hw.hwh (after build)
├── instructions/
│   └── verification_methodology.md
└── README.md               # This file
```

## Building the Bitstream

### Prerequisites
- Xilinx Vivado 2024.1 (or compatible)
- Board files installed for your target board (Vivado ships with ZedBoard files;
  PYNQ-Z2 files may need to be installed from [TUL's board files repo](https://github.com/TUL-PYNQ/pynq-z2))

### Build Commands

```bash
# For PYNQ-Z2
vivado -mode batch -source vivado/build_vivado.tcl -tclargs pynq-z2

# For ZedBoard
vivado -mode batch -source vivado/build_vivado.tcl -tclargs zedboard
```

Run from the `v5_g484-1/` directory, or use absolute paths. Output goes to
`deploy/<board>/tracker_hw.bit` and `deploy/<board>/tracker_hw.hwh`.

## Deploying on the Board

1. Copy the contents of `deploy/<your-board>/` to the board (e.g., via SCP to a PYNQ image).
2. Also copy `track_on_hw.py` and your IQ data file (`L1_20211202_084700_4MHz_IQ.bin`).
3. Run:
   ```bash
   sudo python3 track_on_hw.py <iq_file.bin>
   ```
4. The Python tracking script is **identical for both boards** — it communicates via
   AXI MMIO addresses that are fixed in the block design, not board-dependent.

## For ZedBoard Users: Additional Notes

If you're running on a ZedBoard, you need a Linux image with PYNQ support. Options:

1. **Build PYNQ from source** for ZedBoard using PetaLinux (see the separate
   Diagnostic Guide for known issues with PetaLinux 2024.1).
2. **Use a stock PetaLinux ZedBoard image** and install PYNQ as a pip package:
   ```bash
   pip3 install pynq
   ```
   This is significantly simpler than building the full PYNQ image.

### Known ZedBoard Gotcha: Ethernet PHY Address
The ZedBoard's Marvell 88E1512 PHY typically sits at MDIO address `0` (or `7`),
not address `1` like the PYNQ-Z2. If you're building PYNQ from source and the
board boots without network, update `reg = <1>;` to the correct value in your
device tree (`system-user.dtsi`).
