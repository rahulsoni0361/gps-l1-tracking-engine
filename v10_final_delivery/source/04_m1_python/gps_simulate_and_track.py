"""
GPS L1 C/A Tracking Loop Verification - Simulation
====================================================
Milestone 1 Deliverable

Verifies the FLL-assisted Costas PLL + DLL tracking algorithm by simulation.
Injects a GPS L1 C/A signal with known parameters and confirms:
  - FLL (cross-dot) reduces 50 Hz initial freq error to < 2 Hz in 30 ms
  - DLL (E-L envelope) converges code phase error from +0.4 to < 0.03 chips
  - Costas PLL (2nd-order PI) drives carrier phase error to zero

Architecture: FLL-assisted PLL
  Epochs  0-29:  FLL - cross-dot discriminator, gain alpha=0.5
  Epochs 30+:    Costas PLL - 2nd-order PI loop, Bn = 15 Hz
                 DLL - E-L envelope, Bn = 1 Hz (running from epoch 0)

Loop architecture matches the deployed real-data tracker (02_track.py).

Reference: Kaplan & Hegarty, Understanding GPS: Principles and Applications
"""

import os
import numpy as np, json, time
import matplotlib; matplotlib.use("Agg")
import matplotlib.pyplot as plt
import matplotlib.gridspec as gridspec

FS       = 4.092e6
F_IF     = 1.023e6
F_CODE   = 1.023e6
N_CHIPS  = 1023
N_1MS    = int(FS / 1e3)
CPS      = F_CODE / FS
T        = 1e-3

TRUE_DOPPLER    =  1234.5
TRUE_CODE_PHASE =   372.7
SIGNAL_AMP      =     4.0
NOISE_STD       =     0.5

INIT_FREQ_ERR   =  +50.0
INIT_PHASE_ERR  = np.pi/4
INIT_CODE_ERR   =  +0.4

N_EPOCHS   = 200
FLL_EPOCHS =  30

FLL_ALPHA  = 0.5
PLL_BW     = 15.0
DLL_Kd     = 0.1

G2_TAPS = {1:(2,6),5:(1,9),13:(6,7),15:(8,9),20:(4,7)}

def gen_ca(prn=1):
    t1,t2 = G2_TAPS[prn]; t1-=1; t2-=1
    g1=[1]*10; g2=[1]*10; c=np.empty(N_CHIPS,dtype=np.float32)
    for i in range(N_CHIPS):
        chip=(g1[9]^g2[t1]^g2[t2])&1; c[i]=1.0-2.0*chip
        g1=[(g1[2]^g1[9])&1]+g1[:9]
        g2=[(g2[1]^g2[2]^g2[5]^g2[7]^g2[8]^g2[9])&1]+g2[:9]
    return c

def rep(code, phase, off, n):
    return code[((np.arange(n)*CPS + phase + off) % N_CHIPS).astype(int)]

def cn0_m2(buf):
    """Beaulieu M2 estimator over prompt-power buffer."""
    if len(buf) < 4: return 0.0
    a = np.array(buf)
    M1 = a.mean(); M2 = (a**2).mean()
    Pd = max(np.sqrt(max(2*M1**2 - M2, 0.0)), 1e-30)
    Pn = max(M1 - Pd, 1e-30)
    return float(np.clip(10*np.log10(Pd/(Pn*T)), 0, 100))

def run():
    code = gen_ca(1)
    rng  = np.random.default_rng(42)

    cf = F_IF + TRUE_DOPPLER + INIT_FREQ_ERR
    ph = INIT_PHASE_ERR
    dp = TRUE_CODE_PHASE + INIT_CODE_ERR

    sig_ph = 0.0
    sig_cp = TRUE_CODE_PHASE
    prev_Ip = 1e-9; prev_Qp = 0.0
    err_phas_prev = 0.0
    pow_buf = []
    true_cf = F_IF + TRUE_DOPPLER

    hist = {k:[] for k in
            ['pe','de','fe','cf_err','dp_err',
             'Ip','Qp','cn0','mode','E','L']}

    for ep in range(N_EPOCHS):
        t = np.arange(N_1MS, dtype=np.float64) / FS

        ca  = rep(code, sig_cp, 0.0, N_1MS)
        seg = (SIGNAL_AMP * ca *
               np.cos(2*np.pi*(F_IF+TRUE_DOPPLER)*t + sig_ph) +
               rng.standard_normal(N_1MS) * NOISE_STD).astype(np.float32)
        sig_ph = (sig_ph + 2*np.pi*(F_IF+TRUE_DOPPLER)*(N_1MS/FS)) % (2*np.pi)
        sig_cp = (sig_cp + N_1MS*CPS) % N_CHIPS

        t32 = t.astype(np.float32)
        ci  =  np.cos(2*np.pi*cf*t32 + ph).astype(np.float32)
        cq  = -np.sin(2*np.pi*cf*t32 + ph).astype(np.float32)
        bi  = seg*ci; bq = seg*cq

        ce  = rep(code, dp, -0.5, N_1MS)
        cpp = rep(code, dp,  0.0, N_1MS)
        cl  = rep(code, dp, +0.5, N_1MS)

        Ip = float(bi @ cpp)/N_1MS; Qp = float(bq @ cpp)/N_1MS
        Ie = float(bi @ ce) /N_1MS; Qe = float(bq @ ce) /N_1MS
        Il = float(bi @ cl) /N_1MS; Ql = float(bq @ cl) /N_1MS

        E = float(np.sqrt(Ie*Ie + Qe*Qe))
        L = float(np.sqrt(Il*Il + Ql*Ql))

        # DLL: normalized E-L envelope discriminator
        de = float(0.5*(E-L)/(E+L)) if (E+L) > 1e-12 else 0.0
        dc = -DLL_Kd * de   # chips per epoch

        if ep < FLL_EPOCHS:
            # FLL: cross-dot discriminator
            cross = prev_Ip*Qp - prev_Qp*Ip
            dot_  = prev_Ip*Ip + prev_Qp*Qp
            fe = (float(np.arctan2(cross, dot_)) / (2*np.pi*T)
                  if (abs(cross)+abs(dot_)) > 1e-12 else 0.0)
            cf += FLL_ALPHA * fe
            pe = float(np.arctan2(Qp, Ip))
            mode = 0
        else:
            # PLL: 2nd-order PI loop
            if abs(Ip) > 1e-12:
                err_phas = float(np.arctan(Qp/Ip) / (2*np.pi))   # cycles
                W = PLL_BW / 0.53
                cf += 1.4*W*(err_phas - err_phas_prev) + W*W*err_phas*T
                err_phas_prev = err_phas
            pe = float(np.arctan2(Qp, Ip))
            fe = 0.0
            mode = 1

        ph = (ph + 2*np.pi*cf*(N_1MS/FS)) % (2*np.pi)
        dp = (dp + N_1MS*CPS + dc) % N_CHIPS

        prev_Ip = Ip; prev_Qp = Qp

        pow_buf.append(Ip*Ip + Qp*Qp)
        if len(pow_buf) > 20: pow_buf.pop(0)
        cn = cn0_m2(pow_buf)

        dp_err = (dp - TRUE_CODE_PHASE + N_CHIPS/2) % N_CHIPS - N_CHIPS/2
        hist['pe'].append(float(np.degrees(pe)))
        hist['fe'].append(float(fe))
        hist['de'].append(float(de))
        hist['cf_err'].append(float(cf - true_cf))
        hist['dp_err'].append(float(dp_err))
        hist['Ip'].append(float(Ip)); hist['Qp'].append(float(Qp))
        hist['cn0'].append(float(cn))
        hist['mode'].append(int(mode))
        hist['E'].append(float(E)); hist['L'].append(float(L))

    return hist

def find_lock(arr, win, thr):
    for i in range(win, len(arr)):
        if np.std(arr[max(0,i-win):i]) < thr: return i
    return len(arr)

def verify(hist):
    pe     = np.array(hist['pe'])
    cf_err = np.array(hist['cf_err'])
    dp_err = np.array(hist['dp_err'])
    cn0    = np.array(hist['cn0'])

    fll_ok  = abs(cf_err[FLL_EPOCHS-1]) < 2.0
    pll_lock= find_lock(pe[FLL_EPOCHS:].tolist(), 10, 5.0) + FLL_EPOCHS
    dll_lock= find_lock(dp_err.tolist(), 5, 0.03)
    pll_ok  = pll_lock < N_EPOCHS
    dll_ok  = dll_lock < N_EPOCHS
    freq_ok = abs(cf_err[-1]) < 1.0
    code_ok = abs(dp_err[-1]) < 0.05
    pll_mean_ok = abs(np.mean(pe[pll_lock:])) < 5.0 if pll_ok else False

    snr_locked = (SIGNAL_AMP/2)**2 / (NOISE_STD**2 / N_1MS)
    cn0_theory = 10*np.log10(snr_locked / T)
    start = pll_lock if pll_ok else FLL_EPOCHS
    cn0_meas   = float(np.mean(cn0[start:]))
    cn0_ok     = abs(cn0_meas - cn0_theory) < 8.0

    print()
    print('='*62)
    print('  VERIFICATION RESULTS - Milestone 1')
    print('='*62)
    print(f"  {'Test':<34} {'Value':<18} Result")
    print('  ' + '-'*58)

    def row(n,v,ok): print(f"  {n:<34} {v:<18} {'PASS' if ok else 'FAIL'}")

    row('FLL residual freq error @ 30ms', f'{cf_err[FLL_EPOCHS-1]:+.3f} Hz', fll_ok)
    row('DLL lock time',                  f'{dll_lock} ms',               dll_ok)
    row('DLL final code error',           f'{dp_err[-1]:+.5f} chips',     code_ok)
    row('DLL phase std (locked)',         f'{np.std(dp_err[dll_lock:]):.5f} chips', dll_ok)
    row('PLL lock time',                  f'{pll_lock} ms',               pll_ok)
    row('PLL phase mean (locked)',        f'{np.mean(pe[pll_lock:]):+.2f} deg', pll_mean_ok)
    row('PLL phase std (locked)',         f'{np.std(pe[pll_lock:]):.2f} deg', pll_ok)
    row('Final carrier freq error',       f'{cf_err[-1]:+.4f} Hz',        freq_ok)
    row('CN0 estimate',                   f'{cn0_meas:.1f} vs {cn0_theory:.1f} dBHz', cn0_ok)

    all_ok = all([fll_ok, dll_ok, code_ok, pll_ok, pll_mean_ok, freq_ok, cn0_ok])
    print()
    print(f"  Overall: {'ALL TESTS PASSED' if all_ok else 'SOME TESTS FAILED'}")
    print('='*62)

    return {
        'fll_freq_err_hz':      round(float(cf_err[FLL_EPOCHS-1]), 4),
        'dll_lock_ms':          int(dll_lock),
        'dll_final_err_chips':  round(float(dp_err[-1]), 6),
        'dll_std_chips':        round(float(np.std(dp_err[dll_lock:])), 6),
        'pll_lock_ms':          int(pll_lock),
        'pll_mean_deg':         round(float(np.mean(pe[pll_lock:])), 3),
        'pll_std_deg':          round(float(np.std(pe[pll_lock:])), 3),
        'final_freq_err_hz':    round(float(cf_err[-1]), 5),
        'cn0_estimated_dbhz':   round(float(cn0_meas), 2),
        'cn0_theory_dbhz':      round(float(cn0_theory), 2),
        'all_pass':             bool(all_ok),
    }

def plot(hist, stats):
    eps    = np.arange(N_EPOCHS)
    pe     = np.array(hist['pe']);   de     = np.array(hist['de'])
    cf_err = np.array(hist['cf_err']); dp_err = np.array(hist['dp_err'])
    Ip     = np.array(hist['Ip']);   Qp = np.array(hist['Qp'])
    cn0    = np.array(hist['cn0'])

    pll_lock = stats['pll_lock_ms']
    dll_lock = stats['dll_lock_ms']
    c = '#185FA5'

    fig = plt.figure(figsize=(16, 10), facecolor='white')
    gs  = gridspec.GridSpec(2, 3, figure=fig, hspace=0.48, wspace=0.38)

    ax = fig.add_subplot(gs[0,0])
    ax.plot(eps, Ip, color=c, lw=0.8, label='I_P')
    ax.plot(eps, Qp, color='#888780', lw=0.6, alpha=0.8, label='Q_P')
    ax.axhline(0, color='#D3D1C7', lw=0.4)
    ax.axvline(FLL_EPOCHS, color='#BA7517', lw=1.0, ls=':',
               alpha=0.8, label=f'FLL->PLL @{FLL_EPOCHS}ms')
    ax.set_title('Prompt correlator I/Q', fontsize=10)
    ax.set_xlabel('Epoch (ms)'); ax.set_ylabel('Amplitude')
    ax.legend(fontsize=7); ax.tick_params(labelsize=8)
    ip_mean = float(np.mean(Ip[pll_lock:])) if pll_lock < N_EPOCHS else float(np.mean(Ip[FLL_EPOCHS:]))
    ax.text(0.98, 0.95,
            f'I_P mean = {ip_mean:.2f}  (expected {SIGNAL_AMP/2:.1f})',
            transform=ax.transAxes, ha='right', va='top',
            fontsize=8, color='#0F6E56')

    ax = fig.add_subplot(gs[0,1])
    ax.plot(eps, pe, color=c, lw=0.7)
    ax.axhline(0, color='#D3D1C7', lw=0.4)
    ax.axvline(FLL_EPOCHS, color='#BA7517', lw=1.0, ls=':', alpha=0.8)
    if pll_lock < N_EPOCHS:
        ax.axvline(pll_lock, color='#0F6E56', lw=1.2, ls='--',
                   label=f'PLL lock @ {pll_lock} ms')
        ax.axvspan(pll_lock, N_EPOCHS, alpha=0.06, color='#0F6E56')
        ax.legend(fontsize=8)
    ax.set_title('Costas PLL - phase error', fontsize=10)
    ax.set_xlabel('Epoch (ms)'); ax.set_ylabel('Phase error (deg)')
    ax.tick_params(labelsize=8)
    ax.text(0.98, 0.05,
            f'Mean: {stats["pll_mean_deg"]:+.2f} deg\nStd:  {stats["pll_std_deg"]:.2f} deg',
            transform=ax.transAxes, ha='right', va='bottom',
            fontsize=8, color='#0F6E56')

    ax = fig.add_subplot(gs[0,2])
    ax.plot(eps, de, color=c, lw=0.7, label='DLL disc. output')
    ax.plot(eps, dp_err, color='#993C1D', lw=0.8, alpha=0.85, label='Code phase error')
    ax.axhline(0, color='#D3D1C7', lw=0.4)
    if dll_lock < N_EPOCHS:
        ax.axvline(dll_lock, color='#0F6E56', lw=1.2, ls='--',
                   label=f'DLL lock @ {dll_lock} ms')
    ax.set_title('DLL - E-L envelope discriminator', fontsize=10)
    ax.set_xlabel('Epoch (ms)'); ax.set_ylabel('Chips')
    ax.legend(fontsize=7); ax.tick_params(labelsize=8)
    ax.text(0.98, 0.05,
            f'Final error: {stats["dll_final_err_chips"]:+.4f} chips\n'
            f'Std locked:  {stats["dll_std_chips"]:.5f} chips',
            transform=ax.transAxes, ha='right', va='bottom',
            fontsize=8, color='#0F6E56')

    ax = fig.add_subplot(gs[1,0])
    ax.plot(eps[:FLL_EPOCHS], cf_err[:FLL_EPOCHS], color='#BA7517', lw=1.0, label='FLL phase')
    ax.plot(eps[FLL_EPOCHS:], cf_err[FLL_EPOCHS:], color=c, lw=0.8, label='PLL phase')
    ax.axhline(0, color='#D3D1C7', lw=0.4)
    ax.axvline(FLL_EPOCHS, color='#BA7517', lw=1.0, ls=':', alpha=0.8)
    ax.set_title('Carrier frequency error vs true Doppler', fontsize=10)
    ax.set_xlabel('Epoch (ms)'); ax.set_ylabel('Freq error (Hz)')
    ax.legend(fontsize=8); ax.tick_params(labelsize=8)
    ax.text(0.98, 0.95,
            f'Start: +{INIT_FREQ_ERR:.0f} Hz\n'
            f'After FLL: {cf_err[FLL_EPOCHS-1]:+.2f} Hz\n'
            f'Final: {cf_err[-1]:+.3f} Hz',
            transform=ax.transAxes, ha='right', va='top', fontsize=8)

    ax = fig.add_subplot(gs[1,1])
    ax.plot(eps, dp_err, color=c, lw=0.8)
    ax.axhline(0, color='#D3D1C7', lw=0.4)
    if dll_lock < N_EPOCHS:
        ax.axvline(dll_lock, color='#0F6E56', lw=1.2, ls='--',
                   label=f'Lock @ {dll_lock} ms')
        ax.axvspan(dll_lock, N_EPOCHS, alpha=0.06, color='#0F6E56')
        ax.legend(fontsize=8)
    ax.set_title('DLL - code phase error vs injected', fontsize=10)
    ax.set_xlabel('Epoch (ms)'); ax.set_ylabel('Code phase error (chips)')
    ax.tick_params(labelsize=8)
    ax.text(0.98, 0.95,
            f'Initial: +{INIT_CODE_ERR:.1f} chips\n'
            f'Final:   {dp_err[-1]:+.4f} chips',
            transform=ax.transAxes, ha='right', va='top', fontsize=8)

    ax = fig.add_subplot(gs[1,2])
    cn0_theory = stats['cn0_theory_dbhz']
    ax.plot(eps, cn0, color=c, lw=0.8, label='Estimated CN0')
    ax.axhline(cn0_theory, color='#0F6E56', lw=1, ls='--',
               label=f'Theoretical ~{cn0_theory:.0f} dBHz')
    ax.axhline(30, color='#888780', lw=0.5, ls=':', label='30 dBHz floor')
    ax.set_title('CN0 estimate - M2 estimator', fontsize=10)
    ax.set_xlabel('Epoch (ms)'); ax.set_ylabel('CN0 (dB-Hz)')
    ax.legend(fontsize=7); ax.tick_params(labelsize=8)
    ax.text(0.98, 0.05,
            f'Steady: {stats["cn0_estimated_dbhz"]:.1f} dBHz',
            transform=ax.transAxes, ha='right', va='bottom',
            fontsize=8, color='#0F6E56')

    fig.suptitle(
        f'GPS L1 C/A Tracking Verification (Simulation) - PRN 1\n'
        f'Injected: Doppler={TRUE_DOPPLER:.1f} Hz, '
        f'code={TRUE_CODE_PHASE:.1f} chips, A={SIGNAL_AMP}, noise={NOISE_STD} | '
        f'FLL alpha={FLL_ALPHA} (30ms) -> Costas PLL Bn={PLL_BW} Hz | DLL Kd={DLL_Kd}',
        fontsize=10, y=0.998)
    out = os.path.join(os.path.dirname(os.path.abspath(__file__)), 'simulation_tracking.png')
    fig.savefig(out, dpi=130, bbox_inches='tight', facecolor='white')
    plt.close()
    print(f'[plot] -> {out}')

def main():
    print('='*62)
    print('  GPS Tracking Loop Simulation - Milestone 1')
    print('='*62)
    print(f'  Injected Doppler:    {TRUE_DOPPLER:.1f} Hz')
    print(f'  Injected code phase: {TRUE_CODE_PHASE:.1f} chips')
    print(f'  Signal amp / noise:  {SIGNAL_AMP} / {NOISE_STD}')
    print(f'  Init freq error:     +{INIT_FREQ_ERR:.0f} Hz')
    print(f'  Init phase error:    {np.degrees(INIT_PHASE_ERR):.0f} deg')
    print(f'  Init code error:     +{INIT_CODE_ERR:.1f} chips')
    print()

    t0   = time.time()
    hist = run()
    print(f'[track] {time.time()-t0:.2f}s')

    stats = verify(hist)
    plot(hist, stats)

    jout = os.path.join(os.path.dirname(os.path.abspath(__file__)), 'simulation_results.json')
    with open(jout, 'w') as f:
        json.dump({
            'parameters': {
                'true_doppler_hz':       TRUE_DOPPLER,
                'true_code_phase_chips': TRUE_CODE_PHASE,
                'signal_amp':            SIGNAL_AMP,
                'noise_std':             NOISE_STD,
                'init_freq_err_hz':      INIT_FREQ_ERR,
                'init_phase_err_deg':    float(np.degrees(INIT_PHASE_ERR)),
                'init_code_err_chips':   INIT_CODE_ERR,
                'fll_alpha':             FLL_ALPHA,
                'pll_bn_hz':             PLL_BW,
                'dll_kd':                DLL_Kd,
                'n_epochs':              N_EPOCHS,
                'fll_epochs':            FLL_EPOCHS,
            },
            'results': stats,
        }, f, indent=2)
    print(f'[json] -> {jout}')

if __name__ == '__main__':
    main()
