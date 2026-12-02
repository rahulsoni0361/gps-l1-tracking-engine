"""
GPS L1 C/A Tracking — Client File (4MHz Complex IQ)
====================================================
Reads acquisition_results.json, runs fine Doppler search,
then tracks all strong satellites through 500ms of client data.

Zero-IF: no carrier wipeoff against IF needed.
Carrier wipeoff = remove only the Doppler residual.

v10 (2026-10-19): Milestone 1 re-run on the CTTC 2013 recording (../data/cttc_L1_4MHz_IQ.bin).
Changes vs the June delivery (each marked "v10:" in the code):
  1. file paths relative to this folder;
  2. track DURATION_S seconds of the recording (default 20 s; CLI: python 02_track.py <seconds>);
  3. BUG FIX, DLL sign. coff is the window start: increasing it DELAYS the replica relative
     to the signal. The delivered update coff -= g*(E-L) therefore pushed the code loop the
     wrong way. On the 500 ms Pocket SDR file the code drift was small enough that the error
     never grew past the correlator spacing in 500 ms; on CTTC (Doppler up to +12 kHz, code
     drift ~25 samples/s) lock was lost after ~2 s. Now coff += g*(E-L).
  4. BUG FIX, fractional code phase. The code starts at fractional sample i + j, so the replica
     chip at window sample 0 is -j*CPS (as in the C engine and track.py), not +j*CPS.
  5. per-epoch history saved to results/tracking_history.npz (input to the M2+ comparisons).
Loop structure and bandwidths (FLL 50 epochs, B_FLL 5, B_PLL 15, B_DLL 1 Hz) are unchanged.
"""

import numpy as np
import json, os, sys, time
import matplotlib; matplotlib.use("Agg")
import matplotlib.pyplot as plt
import matplotlib.gridspec as gridspec

HERE        = os.path.dirname(os.path.abspath(__file__))                         # v10: relative paths
# recording: ../data (working tree) or ../../data (delivery package: source/m1_python -> data/)
DATA_FILE   = next((p for p in (os.path.join(HERE, '..', 'data', 'cttc_L1_4MHz_IQ.bin'),
                                os.path.join(HERE, '..', '..', 'data', 'cttc_L1_4MHz_IQ.bin')) if os.path.exists(p)),
                   os.path.join(HERE, '..', '..', 'data', 'cttc_L1_4MHz_IQ.bin'))
ACQ_JSON    = os.path.join(HERE, 'results', 'acquisition_results.json')
OUT_JSON    = os.path.join(HERE, 'results', 'tracking_results.json')
OUT_PLOT    = os.path.join(HERE, 'results', 'tracking_plots.png')
OUT_HIST    = os.path.join(HERE, 'results', 'tracking_history.npz')               # v10
DURATION_S  = float(sys.argv[1]) if len(sys.argv) > 1 else 20.0                  # v10: seconds tracked (20 s = M1 acceptance run)

FS       = 4.000e6
F_IF     = 0.0
F_CODE   = 1.023e6
N_CHIPS  = 1023
N_1MS    = int(FS/1e3)  # 4000
CPS      = F_CODE/FS    # 0.25575 chips/sample
T        = 1e-3

FLL_EPOCHS = 50
B_FLL = 5.0
B_PLL = 15.0
B_DLL = 1.0

G2_TAPS = {
     1:(2,6),  2:(3,7),  3:(4,8),  4:(5,9),  5:(1,9),  6:(2,10),
     7:(1,8),  8:(2,9),  9:(3,10),10:(2,3), 11:(3,4), 12:(5,6),
    13:(6,7), 14:(7,8), 15:(8,9), 16:(9,10),17:(1,4), 18:(2,5),
    19:(3,6), 20:(4,7), 21:(5,8), 22:(6,9), 23:(1,3), 24:(4,6),
    25:(5,7), 26:(6,8), 27:(7,9), 28:(8,10),29:(1,6), 30:(2,7),
    31:(3,8), 32:(4,9),
}

def gen_ca(prn):
    t1,t2=G2_TAPS[prn]; t1-=1; t2-=1
    g1=[1]*10; g2=[1]*10; c=np.empty(N_CHIPS,dtype=np.float32)
    for i in range(N_CHIPS):
        chip=(g1[9]^g2[t1]^g2[t2])&1; c[i]=1.0-2.0*chip
        g1=[(g1[2]^g1[9])&1]+g1[:9]
        g2=[(g2[1]^g2[2]^g2[5]^g2[7]^g2[8]^g2[9])&1]+g2[:9]
    return c

def rep(code,phase,off,n):
    return code[((np.arange(n)*CPS+phase+off)%N_CHIPS).astype(int)]

def load_samples(path):
    raw=np.fromfile(path,dtype=np.int8,count=2*int(DURATION_S*FS))   # v10: DURATION_S only (file is 100 s)
    return (raw[0::2].astype(np.float32)-1j*raw[1::2].astype(np.float32)).astype(np.complex64)

def fine_seeds(samples, candidates):
    """Non-coherent 5-epoch fine Doppler search at 50Hz steps."""
    t = np.arange(N_1MS,dtype=np.float64)/FS
    seeds = []
    print("[fine] Refining Doppler seeds...")
    for r in candidates:
        code = gen_ca(r["prn"])
        best_snr=0; best_fd=r["doppler_hz"]; best_chip=r["code_phase_chips"]
        ca_up = rep(code, 0.0, 0.0, N_1MS).astype(np.complex64)
        ca_fft = np.conj(np.fft.fft(ca_up))
        for fd in np.arange(r["doppler_hz"]-600, r["doppler_hz"]+601, 50):
            corrs = np.zeros(N_1MS)
            for ep in range(5):
                seg=samples[ep*N_1MS:(ep+1)*N_1MS]
                w=np.exp(-1j*2*np.pi*fd*t).astype(np.complex64)
                bb=seg*w
                c=np.abs(np.fft.ifft(np.fft.fft(bb)*ca_fft))**2
                corrs += c
            snr=corrs.max()/corrs.mean()
            if snr>best_snr:
                best_snr=snr; best_fd=fd; best_chip=float(np.argmax(corrs))*CPS
        print(f"  PRN{r['prn']:2d}: {r['doppler_hz']:+.0f}Hz -> "
              f"{best_fd:+.0f}Hz  chip={best_chip:.2f}  SNR={best_snr:.0f}x")
        seeds.append((r["prn"], float(best_fd), float(best_chip)))
    return seeds

def cn0_m2(buf):
    """Beaulieu M2 CN0 estimator with N^2 scaling to prevent float underflow."""
    if len(buf)<4: return 0.0
    a = np.array(buf) * (N_1MS**2)
    M1 = a.mean(); M2 = (a**2).mean()
    val = 2 * (M1**2) - M2
    Pd = max(np.sqrt(max(val, 0.0)), 1e-30)
    Pn = max(M1 - Pd, 1e-30)
    return float(np.clip(10*np.log10(Pd / (Pn * T)), 0, 80))

class Channel:
    def __init__(self, prn, dopp, cp):
        self.prn = prn
        self.code = gen_ca(prn)
        self.coff = float(cp) / F_CODE   # seconds
        self.fd = float(dopp)
        self.adr = 0.0
        self.ch_lock = 0
        self.prev_Ip = 0.0
        self.prev_Qp = 0.0
        self.err_phas_prev = 0.0
        self.pow_buf = []
        self.h = {k: [] for k in ['ep', 'Ip', 'Qp', 'pll_e', 'dll_e', 'cf', 'dp', 'cn0']}

    def step(self, ep, samples):
        tau = T
        fc = self.fd
        self.adr += self.fd * tau
        self.coff -= self.fd / 1.57542e9 * tau

        i = int(self.coff * FS) % N_1MS
        j = (self.coff * FS) % 1.0

        phi = self.adr + fc * i / FS

        start_idx = ep * N_1MS + i
        if start_idx + N_1MS > len(samples):
            return False

        seg = samples[start_idx : start_idx + N_1MS]
        n = len(seg)

        t = np.arange(n, dtype=np.float32) / FS
        ci = np.cos(2*np.pi*(fc*t + phi)).astype(np.float32)
        cq = -np.sin(2*np.pi*(fc*t + phi)).astype(np.float32)

        bi = seg.real*ci - seg.imag*cq
        bq = seg.real*cq + seg.imag*ci

        dp_frac = -j * CPS                     # v10: was +j*CPS (fix 4, see header)
        ce  = rep(self.code, dp_frac, -0.5, n)
        cpp = rep(self.code, dp_frac,  0.0, n)
        cl  = rep(self.code, dp_frac, +0.5, n)

        Ip = float(bi@cpp)/n;  Qp = float(bq@cpp)/n
        Ie = float(bi@ce)/n;   Qe = float(bq@ce)/n
        Il = float(bi@cl)/n;   Ql = float(bq@cl)/n

        E = float(np.sqrt(Ie*Ie+Qe*Qe))
        L = float(np.sqrt(Il*Il+Ql*Ql))

        self.ch_lock += 1

        # --- Carrier loop ---
        if self.ch_lock < FLL_EPOCHS:
            if self.ch_lock >= 2:
                dot   = Ip*self.prev_Ip + Qp*self.prev_Qp
                cross = Ip*self.prev_Qp - Qp*self.prev_Ip
                if dot != 0.0:
                    err_freq = np.arctan(cross/dot) / (2.0*np.pi)
                    self.fd -= B_FLL / 0.25 * err_freq
            pe = float(np.arctan2(Qp, Ip))
        else:
            if Ip != 0.0:
                err_phas = np.arctan(Qp/Ip) / (2.0*np.pi)
                W = B_PLL / 0.53
                self.fd += 1.4*W*(err_phas - self.err_phas_prev) + W*W*err_phas*T
                self.err_phas_prev = err_phas
            pe = float(np.arctan2(Qp, Ip))

        # --- DLL loop ---
        # Normalized E-L envelope discriminator (output in chips).
        # Correction applied in seconds to coff: de [chips] * T/F_CODE [s/chip].
        de = 0.0
        if E + L > 0.0:
            de = (E - L) / (E + L) / 2.0          # chips, range [-0.5, 0.5]
            self.coff += (B_DLL * T) * de / F_CODE  # seconds per epoch.  v10: was -= (fix 3, see header)

        self.prev_Ip = Ip
        self.prev_Qp = Qp

        self.pow_buf.append(Ip*Ip + Qp*Qp)
        if len(self.pow_buf) > 20:
            self.pow_buf.pop(0)
        cn = cn0_m2(self.pow_buf)

        h = self.h
        h['ep'].append(ep)
        h['Ip'].append(Ip)
        h['Qp'].append(Qp)
        pe_folded = (pe + np.pi/2) % np.pi - np.pi/2
        h['pll_e'].append(float(np.degrees(pe_folded)))
        h['dll_e'].append(de)
        h['cf'].append(self.fd)
        h['dp'].append(self.coff * F_CODE)
        h['cn0'].append(cn)
        return True

def plot(channels):
    if not channels:
        print("[plot] no channels to plot")
        return
    n=len(channels)
    fig=plt.figure(figsize=(16,4*n),facecolor='white')
    gs=gridspec.GridSpec(n,4,figure=fig,hspace=0.55,wspace=0.40)
    col=['#185FA5','#0F6E56','#993C1D','#534AB7']
    for row,ch in enumerate(channels):
        h=ch.h; eps=h['ep']; c=col[row%4]
        lbl=f'PRN {ch.prn}'
        ax=fig.add_subplot(gs[row,0])
        ax.plot(eps,h['Ip'],color=c,lw=0.8,label='I_P')
        ax.plot(eps,h['Qp'],color='#888780',lw=0.5,alpha=0.7,label='Q_P')
        ax.axhline(0,color='#D3D1C7',lw=0.4)
        ax.set_title(f'{lbl} — Prompt I/Q',fontsize=9)
        ax.set_xlabel('Epoch (ms)',fontsize=8); ax.set_ylabel('Amplitude',fontsize=8)
        ax.legend(fontsize=7); ax.tick_params(labelsize=7)

        ax=fig.add_subplot(gs[row,1])
        ax.plot(eps,h['pll_e'],color=c,lw=0.8)
        ax.axhline(0,color='#D3D1C7',lw=0.4)
        ax.axvline(FLL_EPOCHS,color='#BA7517',lw=1,ls=':',alpha=0.7)
        ax.set_title(f'{lbl} — PLL phase error',fontsize=9)
        ax.set_xlabel('Epoch (ms)',fontsize=8); ax.set_ylabel('deg',fontsize=8)
        ax.tick_params(labelsize=7)

        ax=fig.add_subplot(gs[row,2])
        ax.plot(eps,h['dll_e'],color=c,lw=0.8)
        ax.axhline(0,color='#D3D1C7',lw=0.4)
        ax.set_title(f'{lbl} — DLL error',fontsize=9)
        ax.set_xlabel('Epoch (ms)',fontsize=8); ax.set_ylabel('chips',fontsize=8)
        ax.tick_params(labelsize=7)

        ax=fig.add_subplot(gs[row,3])
        ax.plot(eps,h['cn0'],color=c,lw=0.8)
        ax.axhline(30,color='#888780',lw=0.5,ls='--',label='30 dBHz')
        ax.set_title(f'{lbl} — CN0',fontsize=9)
        ax.set_xlabel('Epoch (ms)',fontsize=8); ax.set_ylabel('dBHz',fontsize=8)
        ax.legend(fontsize=7); ax.tick_params(labelsize=7)

    fig.suptitle(f'GPS L1 C/A Tracking — {os.path.basename(DATA_FILE)}  '      # v10: file name from DATA_FILE
                 f'(zero-IF, 4MHz IQ, {DURATION_S:g} s)',fontsize=11,y=0.998)
    fig.savefig(OUT_PLOT,dpi=130,bbox_inches='tight',facecolor='white')
    plt.close(); print(f'[plot] -> {OUT_PLOT}')

def main():
    print("="*55)
    print("  GPS L1 C/A Tracker — 4MHz IQ Client File")
    print("="*55)
    os.makedirs(os.path.dirname(OUT_JSON), exist_ok=True)                       # v10: relative paths

    samples=load_samples(DATA_FILE)
    print(f"[load] {len(samples):,} complex samples  ({len(samples)/FS*1000:.0f} ms)")

    with open(ACQ_JSON) as f:
        acq=json.load(f)

    top4 = sorted(acq["all_prns"], key=lambda r: -r["snr"])[:4]
    seeds=fine_seeds(samples, top4)

    channels=[Channel(*s) for s in seeds]
    N=len(samples)//N_1MS
    print(f"\n[track] {len(channels)} channels x {N} epochs")
    t0=time.time()
    for ep in range(N):
        all_ok = True
        for ch in channels:
            ok = ch.step(ep, samples)
            if not ok:
                all_ok = False
        if not all_ok:
            break
        if (ep+1)%50==0:
            s=' '.join(f'PRN{c.prn}:{c.h["cn0"][-1]:.0f}dBHz' for c in channels)
            print(f"  ep{ep+1:3d}/{N}  {s}")
    print(f"[track] {time.time()-t0:.1f}s")

    print()
    print(f"  {'PRN':>4}  {'CN0':>8}  {'PLL std':>8}  {'DLL std':>9}")
    print(f"  {'-'*4}  {'-'*8}  {'-'*8}  {'-'*9}")
    for ch in channels:
        pe=np.std(ch.h['pll_e'][-100:])
        de=np.std(ch.h['dll_e'][-100:])
        cn=np.mean(ch.h['cn0'][-50:])
        print(f"  {ch.prn:4d}  {cn:6.1f}dBHz  {pe:6.2f}deg  {de:7.5f}ch")

    plot(channels)

    out={"file":os.path.basename(DATA_FILE),"fs_hz":FS,"f_if_hz":F_IF,
         "format":"complex IQ zero-IF",
         "channels":[{
             "prn":int(ch.prn),
             "cn0_mean":round(float(np.mean(ch.h['cn0'][-50:])),2),
             "pll_std_deg":round(float(np.std(ch.h['pll_e'][-100:])),3),
             "dll_std_chips":round(float(np.std(ch.h['dll_e'][-100:])),6),
             "final_doppler_hz":round(float(ch.h['cf'][-1]),3),
             "n_epochs":int(len(ch.h['ep']))
         } for ch in channels]}
    with open(OUT_JSON,"w") as f: json.dump(out,f,indent=2)
    print(f"[saved] {OUT_JSON}")
    # v10: per-epoch history, one key per PRN and quantity, e.g. prn01_cf (Doppler Hz), prn01_Ip
    np.savez(OUT_HIST, **{f"prn{ch.prn:02d}_{k}": np.asarray(v) for ch in channels for k, v in ch.h.items()})
    print(f"[saved] {OUT_HIST}")

if __name__=="__main__":
    main()
