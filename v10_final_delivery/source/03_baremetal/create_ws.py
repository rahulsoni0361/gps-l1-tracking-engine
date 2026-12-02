"""
create_ws.py -- build the Milestone 5 bare-metal apps (lwIP Ethernet server) for both boards.

Run with the Vitis Python interpreter:
    vitis -s create_ws.py            (from this folder; Vitis 2026.1 here, 2024.1 at the client)

What it does, per board:
  1. platform component from the frozen hardware (hw/<board>.xsa, copied from v9, PL unchanged);
  2. app component from AMD's "lwip_tcp_perf_server" template -- chosen over lwip_echo_server because
     its lwIP settings are tuned for throughput (64 KB TCP window and send buffer, 16k pbuf pool,
     512 RX/TX descriptors); the run streams 32 MB/s into the board;
  3. replaces the template's perf-server logic with src/gps_server.c and our main.c;
  4. builds the ELF.
The workspace is disposable: delete vitis_ws/ and re-run to regenerate.
"""
import vitis, os, shutil, glob

HERE = os.path.dirname(os.path.abspath(__file__))
# The workspace AND the XSA must sit on a path WITHOUT SPACES: with a space (e.g. "C:/My Projects/...")
# Vitis 2026.1 fails platform creation with "'standalone' is an invalid os. Valid OSes are '[]'".
# Override with GPS_M5_WS if C:/vws is not suitable.
# A fresh, timestamped workspace per run: deleting the previous one often fails on Windows because a
# Vitis server/indexer still holds files. The chosen path is written to ws_path.txt for make_boot.py.
import time
WS = os.environ.get("GPS_M5_WS", "C:/vws/gps_m5_" + time.strftime("%Y%m%d_%H%M%S"))
HWDIR = WS + "_hw"            # sibling, not inside: Vitis refuses a pre-populated workspace folder
os.makedirs(HWDIR)
open(os.path.join(HERE, "ws_path.txt"), "w").write(WS + "\n")
BOARDS = {}
for b in ("pynq_z2", "zedboard"):
    BOARDS[b] = os.path.join(HWDIR, f"{b}.xsa")
    shutil.copy(os.path.join(HERE, "hw", f"{b}.xsa"), BOARDS[b])

LWIP_CFG = {"lwip220_api_mode": "RAW_API", "lwip220_dhcp": "true", "lwip220_lwip_dhcp_does_acd_check": "true",
            "lwip220_ipv6_enable": "false", "lwip220_mem_size": "524288", "lwip220_memp_n_pbuf": "1024",
            "lwip220_memp_n_tcp_seg": "1024", "lwip220_n_rx_descriptors": "512", "lwip220_n_tx_descriptors": "512",
            "lwip220_pbuf_pool_size": "16384", "lwip220_tcp_snd_buf": "65535", "lwip220_tcp_wnd": "65535"}

# ---- lwip220 metadata workaround (Vitis 2026.1) --------------------------------------------------
# lwip220.yaml lists its Ethernet drivers as a plain mapping {emacps, axiethernet, emaclite}. The
# 2026.1 validator (pyesw/utils.py parse_depends_schema) treats a plain mapping as ALL-required, so on
# a Zynq PS (emacps only) lwip220 is silently dropped from lib_list.yaml and set_lib() then fails with
# "lwip220 Library is not valid for the given processor: ps7_cortexa9_0". The intended meaning is
# "any one of"; the validator supports that as 'anyOf'. We copy the installed library unchanged into a
# local repo as v1_5 (so it wins version resolution) and rewrite ONLY the depends block to anyOf.
# The Vitis install is not modified. At the client (2024.1) this step is harmless if not needed.
# Vitis install location: taken from XILINX_VITIS (set by the Vitis launcher / settings64), so the
# script is not tied to one version (developed on 2026.1; the client uses 2024.1).
VITIS_ROOT = os.environ.get("XILINX_VITIS", "C:/AMDDesignTools/2026.1/Vitis").replace("\\", "/")
VITIS_ESW = f"{VITIS_ROOT}/data/embeddedsw"
REPO = WS + "_swrepo"
lwips = sorted(glob.glob(f"{VITIS_ESW}/ThirdParty/sw_services/lwip220_v*"),
               key=lambda p: [int(x) for x in p.rsplit("_v", 1)[1].split("_")])
patched = False
if lwips:
    LWIP_SRC = lwips[-1]
    major, minor = LWIP_SRC.rsplit("_v", 1)[1].split("_")
    LWIP_DST = f"{REPO}/ThirdParty/sw_services/lwip220_v{major}_{int(minor) + 1}"   # one minor up: wins resolution
    t = open(os.path.join(LWIP_SRC, "data", "lwip220.yaml"), encoding="utf-8-sig").read()   # -sig drops the BOM
    # Patch only when the install has the 2026.1 shape (plain-mapping depends incl. axiethernet/emaclite).
    if "\ndepends:\n" in t and "emaclite:" in t[t.index("\ndepends:\n"):]:
        shutil.copytree(LWIP_SRC, LWIP_DST)
        yml = os.path.join(LWIP_DST, "data", "lwip220.yaml")
        tail = t[t.index("\ndepends:\n"):]               # block runs to the end of emaclite's 'interrupts' line
        end = tail.index("interrupts", tail.index("emaclite:")) + len("interrupts")
        old_dep = tail[:end + 1]                          # include the newline
        # 'anyOf' passes the validator but the CMake metadata step (bmcmake_metadata_xlnx.py) then looks for
        # a driver called "anyOf". So: plain form, emacps only -- the MAC both target boards (Zynq PS GEM0) use.
        new_dep = ("\ndepends:\n    emacps:\n        - reg\n        - interrupts\n")
        assert t.count(old_dep) == 1, "lwip220.yaml depends block not found as expected"
        import stat
        os.chmod(yml, stat.S_IWRITE | stat.S_IREAD)      # install files are read-only; the copy keeps that
        # Second defect, same file: it starts with a UTF-8 BOM. On Windows the repo scanner reads it in the
        # default codepage, the YAML parse fails and lwip220 is silently left out of the repo index.
        # The copy is written without the BOM.
        open(yml, "w", encoding="utf-8").write(t.replace(old_dep, new_dep))
        patched = True
        print("patched", yml, flush=True)
if not patched:
    print("lwip220 metadata patch not needed for this Vitis version; using the installed library", flush=True)

client = vitis.create_client()
client.set_workspace(WS)
if patched:
    client.add_embedded_sw_repo(level="LOCAL", path=REPO)
    try:                               # 2026.1: rescan has an internal kwarg bug (_rescanSwRepo(path=...))
        client.rescan_embedded_sw_repo(REPO)
    except TypeError as e:
        print("rescan skipped:", e, flush=True)
    print("sw repos:", client.get_embedded_sw_repo(), flush=True)

for board, xsa in BOARDS.items():
    plat_name, app_name = f"plat_{board}", f"gps_m5_{board}"
    print(f"=== {board}: platform from {xsa}", flush=True)
    plat = client.create_platform_component(name=plat_name, hw_design=xsa, os="standalone",
                                            cpu="ps7_cortexa9_0", domain_name="standalone_domain")
    # lwIP in the domain, with the lwip_tcp_perf_server template's own settings (its throughput tuning).
    dom = plat.get_domain(name="standalone_domain")
    dom.set_lib(lib_name="lwip220")
    for k, v in LWIP_CFG.items():
        dom.set_config(option="lib", param=k, value=v, lib_name="lwip220")
    plat.build()
    xpfm = os.path.join(WS, plat_name, "export", plat_name, f"{plat_name}.xpfm")

    # Empty app, not the lwIP template: in the SDT flow the template's platform code needs a TTC/AXI
    # timer and its validator refuses this hardware ("requires at least one timer hardware instance").
    # Our src/ supplies main.c, gps_server.c and a polled-timer platform layer (platform_gps.c).
    print(f"=== {board}: app {app_name} (empty_application + src/)", flush=True)
    app = client.create_app_component(name=app_name, platform=xpfm, domain="standalone_domain",
                                      template="empty_application")
    src = os.path.join(WS, app_name, "src")
    for f in glob.glob(os.path.join(HERE, "src", "*.[ch]")):
        shutil.copy(f, src)
    uc = os.path.join(src, "UserConfig.cmake")              # link lwip220 (the empty app does not)
    t = open(uc).read()
    assert t.count("set(USER_LINK_LIBRARIES\n") == 1
    open(uc, "w").write(t.replace("set(USER_LINK_LIBRARIES\n", "set(USER_LINK_LIBRARIES\n    lwip220\n    xiltimer\n    m\n"))   # m: round/fmod/atan/sqrt in the loop maths
    ld = os.path.join(src, "lscript.ld")                    # stack/heap as in the lwIP template (0xA000)
    t = open(ld).read()
    for sym in ("_STACK_SIZE", "_HEAP_SIZE"):
        old = f"{sym} = DEFINED({sym}) ? {sym} : 0x2000;"
        assert t.count(old) == 1, old
        t = t.replace(old, f"{sym} = DEFINED({sym}) ? {sym} : 0xA000;")
    open(ld, "w").write(t)
    print(f"=== {board}: build", flush=True)
    app.build()
    elf = os.path.join(WS, app_name, "build", f"{app_name}.elf")
    print(f"=== {board}: ELF {'OK ' + str(os.path.getsize(elf)) + ' bytes' if os.path.exists(elf) else 'MISSING'}", flush=True)
