"""
gpslib.py -- shared constants and helpers for the Milestone 4/5 PC chain.

Conventions (identical to the delivered 01_acquire.py / 02_track_reference.py so the
board, the Python reference and these scripts all agree):
  * samples are int8 interleaved I,Q, zero-IF, FS = 4.000 MHz, 1 ms = 4000 samples
  * complex sample = I + jQ, carrier wipe-off is exp(-j*2*pi*fd*t)
  * positive fd = receiver sees the signal above nominal L1
"""
import numpy as np

FS      = 4.0e6
N_1MS   = 4000
F_CODE  = 1.023e6
F_L1    = 1575.42e6
N_CHIPS = 1023
CPS     = F_CODE / FS          # chips advanced per sample at nominal code rate
C_LIGHT = 299792458.0

_G2 = {1:(2,6),2:(3,7),3:(4,8),4:(5,9),5:(1,9),6:(2,10),7:(1,8),8:(2,9),9:(3,10),10:(2,3),
       11:(3,4),12:(5,6),13:(6,7),14:(7,8),15:(8,9),16:(9,10),17:(1,4),18:(2,5),19:(3,6),
       20:(4,7),21:(5,8),22:(6,9),23:(1,3),24:(4,6),25:(5,7),26:(6,8),27:(7,9),28:(8,10),
       29:(1,6),30:(2,7),31:(3,8),32:(4,9)}

def gen_ca(prn):
    """1023 C/A chips as +1/-1 float32 (chip value 1 -> -1)."""
    g1 = [1]*10; g2 = [1]*10
    a, b = _G2[prn]
    out = np.empty(N_CHIPS, np.float32)
    for i in range(N_CHIPS):
        c = g1[9] ^ g2[a-1] ^ g2[b-1]
        out[i] = 1.0 - 2.0*c
        f1 = g1[2] ^ g1[9]
        f2 = g2[1]^g2[2]^g2[5]^g2[7]^g2[8]^g2[9]
        g1 = [f1] + g1[:9]
        g2 = [f2] + g2[:9]
    return out

_cache = {}
def code_1ms(prn):
    """The PRN code sampled at FS for one 1 ms period (4000 samples, float32)."""
    if prn not in _cache:
        ca = gen_ca(prn)
        idx = np.floor(np.arange(N_1MS) * F_CODE / FS).astype(int) % N_CHIPS
        _cache[prn] = ca[idx]
    return _cache[prn]

def load_ms(path, start_ms, n_ms, conj=False):
    """Read n_ms milliseconds starting at start_ms as complex64 (I + jQ)."""
    raw = np.fromfile(path, dtype=np.int8, count=2*N_1MS*n_ms, offset=2*N_1MS*start_ms)
    iq = raw[0::2].astype(np.float32) + 1j*raw[1::2].astype(np.float32)
    return np.conj(iq) if conj else iq
