"""decode_all.py TRACK_DIR  -- run nav decode on every track_prnXX.npz and print what was recovered."""
import sys, glob, numpy as np
import nav

d = sys.argv[1]
for f in sorted(glob.glob(d + "/track_prn*.npz")):
    z = np.load(f)
    rec = {k: z[k] for k in z.files}
    o = nav.decode_sat(rec)
    if o["eph"]:
        e = o["eph"]
        print(f"      week {e['week']}  toe {e['toe']:.0f}  toc {e['toc']:.0f}  sqrtA {e['sqrta']:.3f}  ecc {e['ecc']:.6f}  "
              f"health {e['health']}  iodc {e['iodc']}  af0 {e['af0']:.3e}  tgd {e['tgd']:.3e}")
    if o["subframes"]:
        s0 = o["subframes"][0]
        print(f"      first valid subframe: id {s0['sfid']} pol {s0['pol']} TOW(start) {(s0['tow_cnt']-1)*6} s")
