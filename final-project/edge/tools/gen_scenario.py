#!/usr/bin/env python3
"""Generate Wokwi scenario.yml that animates the ACS712-stand-in slide
potentiometer through STARTUP-CURRENT (inrush) turn-on events for a Heater and
a Microwave, with idle (off) gaps between them.

Per the lecturer's direction, the 1D-CNN is trained on the TURN-ON transient
(first 1 s after switch-on), not the steady-state waveform. The training
generators (training/extract_weights.py) are, for a 1-s / 100-sample window
(t = k/(N-1) over [0,1]):

  heater_start   : amp(t)*sin(2*pi*50*t),  amp = a_ss + (a_cold-a_ss)*exp(-t/tau)
                   (pure 50 Hz, modest cold-element inrush -> steady)
  microwave_start: sin(2*pi*50*t) + 0.5*sin(2*pi*200*t)
                   + a0*exp(-t/tau)*(1 + 0.3*sin(2*pi*200*t))
                   (large decaying ADDITIVE cap-charging surge + SMPS distortion)

The scenario plays a deterministic representative of each transient (fixed
mid-range params; the model was trained with jittered params so it generalises).
A Wokwi potentiometer is DC, so to make the model *see* the AC+inrush signature
we drive `control: position` every 10 ms (== firmware SAMPLE_DT_MS = 100 Hz).
ADC math in read_current_amps():
    v_mV   = position * 3300
    I_amps = (v_mV - 1650) / 185
inverse:  position = (1650 + 185*I)/3300 = 0.5 + I*0.05606  (clamped to [0.02,0.98]).

Segment shape: idle (0 A) -> ON (startup transient over the first 1 s, then the
steady-state waveform KEEPS FLOWING) -> idle. The firmware's event detector sees
current rise from the idle baseline at each turn-on, captures the next 1-s window
(= the transient) and classifies it; the continuing steady-state then keeps the
appliance "on" so the cloud can accumulate on-duration for the HEATER_LEFT_ON
(> ALERT_WINDOW_S) alert. NB: do NOT hold at a single t=1.0 sample -- for the
heater that is a 50 Hz zero-crossing (sin(100*pi)=0) so the "held" value reads
as idle and the on-duration never accumulates.

Run:  python3 tools/gen_scenario.py > scenario.yml
"""
import math, sys

N            = 100                  # WINDOW_SIZE — the model's 1-s / 100-sample window
DT_S         = 0.010                # 10 ms — matches firmware SAMPLE_DT_MS (100 Hz)
VREF_MV      = 3300.0
HALF_MV      = VREF_MV / 2.0        # ACS712 quiescent = Vcc/2 => 0 A
ACS_MV_PER_A = 185.0                # 5 A module (185 mV/A); see main.cpp ACS_MV_PER_A

def amps_to_pos(I):
    p = (HALF_MV + ACS_MV_PER_A * I) / VREF_MV
    return max(0.02, min(0.98, p))  # clamp off the ADC rails

# --- Deterministic startup-transient waveforms (representative of the training
#     distribution). t in [0,1] seconds = one inference window starting at turn-on.
def w_heater_start(t):
    a_cold, a_ss, tau = 1.80, 1.50, 0.40          # mid of the training ranges
    amp = a_ss + (a_cold - a_ss) * math.exp(-t / tau)
    return amp * math.sin(2 * math.pi * 50.0 * t)

def w_microwave_start(t):
    a0, tau = 2.10, 0.26                          # mid of the training ranges
    mains = math.sin(2 * math.pi * 50.0 * t)
    harm  = 0.5 * math.sin(2 * math.pi * 200.0 * t)
    surge = a0 * math.exp(-t / tau) * (1.0 + 0.3 * math.sin(2 * math.pi * 200.0 * t))
    return mains + harm + surge

def w_idle(t):
    return 0.0

# (label, duration_s, waveform-or-None). ON segments: the transient is traced
# over the first 1 s (t = k/(N-1)), then HELD at the settled value so the
# appliance reads clearly "on" before the next idle (off) gap. Idle gaps give
# the firmware's baseline detector time to settle back to 0 A.
SEGMENTS = [
    ("idle",           1.5, w_idle),
    # Heater must stay ON longer than ALERT_WINDOW_S (20 s sim) so the cloud's
    # HEATER_LEFT_ON alert can actually fire and be observed in the demo.
    ("heater-on",     25.0, w_heater_start),
    ("idle",           1.0, w_idle),
    ("microwave-on",   2.0, w_microwave_start),
    ("idle",           1.0, w_idle),
]

def main():
    L = []
    L.append("name: 'Smart-Grid Demo: startup-current (inrush) HEATER then MICROWAVE'")
    L.append("version: 1")
    L.append("author: 'Riyadi H2A025002'")
    L.append("steps:")
    # Gate on the boot banner + a delay that covers self-test and lets TaskSensor
    # begin sampling. (VS Code Wokwi reaches the LAN broker; wokwi-cli cloud does
    # not, but [INFER] still fires on the serial line regardless of network.)
    L.append("  # --- let the device boot + run self-test + start sampling ---")
    L.append("  - wait-serial: '[BOOT] fw build'")
    L.append("  - delay: 12000ms")
    n = 0
    for label, dur, fn in SEGMENTS:
        ticks = int(round(dur / DT_S))
        L.append(f"  # --- {label.upper()} ({dur:.1f}s, {ticks} steps @ 100 Hz) ---")
        for k in range(ticks):
            # Transient traced over the first 1 s using the training phase
            # convention t = k/(N-1) (matches extract_weights.py's linspace, so
            # the firmware's captured turn-on window is in-distribution). Beyond
            # 1 s, KEEP ADVANCING t so the steady-state waveform keeps flowing --
            # do NOT clamp to t=1.0: for the heater that is a 50 Hz zero-crossing
            # (sin(100*pi)=0) so a held value there reads as idle and the cloud's
            # on-duration never accumulates toward HEATER_LEFT_ON.
            t = k / (N - 1)
            I = w_idle(t) if fn is None else fn(t)
            p = amps_to_pos(I)
            L.append("  - set-control:")
            L.append("      part-id: acs")
            L.append("      control: position")
            L.append(f"      value: {p:.4f}")
            L.append("  - delay: 10ms")
            n += 1
    L.append(f"  # --- end (drove {n} pot samples over ~{n*DT_S:.1f}s) ---")
    sys.stdout.write("\n".join(L) + "\n")

if __name__ == "__main__":
    main()
