"""make_acq_v10.py -- acquisition file for the converted recording.

Input: the long-integration acquisition written by acq.py on the I+jQ recording (cttc_prep.py output).
Output: the same satellites, Doppler and code phase, marked conj=true and pointing at the converted file.
Doppler and code phase do not change: negating Q in the file and reading it as I-jQ gives back exactly the
same complex samples. conj=true makes m4_client.py send the bytes unmodified and track.py read I-jQ --
the same path as the original Pocket SDR file.

Usage: python make_acq_v10.py ACQ_JSON_IPLUSJQ CONVERTED_IQ_BIN OUT_JSON"""
import sys, json, os
src, iq, out = sys.argv[1:4]
a = json.load(open(src))
a["iq"] = os.path.basename(iq)
a["conj"] = True
a["note"] = "from acq.py on the I+jQ recording; file Q-negated by make_iq_conj.py, so conj=true (read as I-jQ)"
json.dump(a, open(out, "w"), indent=2)
print("wrote", out, "sats", [s["prn"] for s in a["sats"]])
