#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
Track 3: Smart Grid Appliance Disaggregation — Model Export (TFLM)
===================================================================
Deterministic re-training of the 1D-CNN appliance classifier and export of the
INT8-quantized model to a flash C-array header for on-device TensorFlow Lite
for Microcontrollers (TFLM) inference on the ESP32.

The ESP32 firmware runs the quantized 1D-CNN through the TFLM
MicroInterpreter (AllOpsResolver) over the INT8 FlatBuffer emitted here. The
.tflite bytes are wrapped as `const unsigned char g_model_tflite[]` (mapped to
flash/.rodata); the quantization scale + zero-point live inside the FlatBuffer
itself, so no hand-coded weights are needed on the device. A Python-side
verification pass runs the same .tflite via the TFLite Interpreter and records
INT8 accuracy + tensor quant params for the report (W11/W12).

RIYADI - H2A025002 - MTE25113 IoT Pertemuan 12 (Final Project, Track 3)
"""
import os
import zipfile

import numpy as np
import tensorflow as tf

# --------------------------------------------------------------------------- #
# Paths
# --------------------------------------------------------------------------- #
HERE        = os.path.dirname(os.path.abspath(__file__))
PROJECT     = os.path.dirname(HERE)
RESULTS_DIR = os.path.join(HERE, "results")
HEADER_OUT  = os.path.join(PROJECT, "edge", "src", "model_tflite.h")
ZIP_OUT     = os.path.join(HERE, "final_project_assets.zip")

os.makedirs(RESULTS_DIR, exist_ok=True)
os.makedirs(os.path.dirname(HEADER_OUT), exist_ok=True)

# --------------------------------------------------------------------------- #
# Determinism
# --------------------------------------------------------------------------- #
SEED = 42
np.random.seed(SEED)
tf.random.set_seed(SEED)

# --------------------------------------------------------------------------- #
# 1. Startup-current (inrush) signatures.
#    Per the lecturer's direction, the classifier discriminates appliances by
#    their TURN-ON transient, not the steady-state waveform. Each window is the
#    first 1 s after switch-on (t=0 = turn-on), sampled at 100 Hz (WINDOW=100),
#    using the SAME phase convention as the firmware (t = k/(N-1) via linspace).
#
#    - Heater (resistive): a PURE 50 Hz sine whose amplitude starts a little
#      high (cold element, R_cold < R_hot) and decays smoothly to steady-state.
#    - Microwave (SMPS + magnetron): a large, distorted (50 + 200 Hz) inrush
#      (capacitor charging + transformer magnetizing) that decays sharply into
#      the steady distorted waveform.
#    Per-sample jitter: inrush magnitude, time constant, the TURN-ON PHASE on
#    the mains cycle (an appliance can switch on at any phase — randomizing it
#    also matches the firmware, which captures from the detection edge at an
#    arbitrary phase), and the sensor-noise scale. A stratified train/test split
#    gives an HONEST test accuracy (the prior build evaluated on training data).
# --------------------------------------------------------------------------- #
WINDOW     = 100      # samples per inference window (1 s @ 100 Hz)
NUM_SAMPLE = 2500     # windows per class (5 000 total) — expanded for robustness
TEST_FRAC  = 0.20     # held-out test fraction (stratified)

def _inrush_surge(t: np.ndarray, a0: float, tau: float) -> np.ndarray:
    """Decaying ADDITIVE inrush (capacitor-charging surge) with 200 Hz ripple.
    Additive — not modulated by the mains — so the surge is visible at every
    sample and is not suppressed by the 50 Hz / 100 Hz aliasing."""
    return a0 * np.exp(-t / tau) * (1.0 + 0.3 * np.sin(2 * np.pi * 200.0 * t))

def generate_signature(appliance: str, samples: int = WINDOW) -> np.ndarray:
    t = np.linspace(0.0, 1.0, samples)            # 1 s window; matches firmware ph=k/(N-1)
    ph0  = np.random.uniform(0.0, 2.0 * np.pi)    # random turn-on phase on the mains cycle
    nsc  = np.random.uniform(0.7, 1.3)            # sensor-noise scale variation
    mains = np.sin(2 * np.pi * 50.0 * t + ph0)
    if appliance == "Microwave":
        # SMPS inrush: a large decaying ADDITIVE surge (cap-charging + transformer
        # magnetizing) + 200 Hz switch-mode distortion (coherent 4th harmonic),
        # settling into the steady distorted waveform. Surge is phase-independent.
        a0  = np.random.uniform(1.8, 2.4)         # inrush magnitude (~2–2.4 A surge)
        tau = np.random.uniform(0.20, 0.32)       # inrush time constant (s)
        harm = 0.5 * np.sin(2 * np.pi * 200.0 * t + 4.0 * ph0) * np.random.random(samples)
        return (mains + harm) + _inrush_surge(t, a0, tau) + 0.05 * nsc * np.random.normal(0.0, 0.1, samples)
    # Heater: pure 50 Hz with a modest cold-element amplitude decay (R_cold<R_hot);
    # no inrush spike (resistive) — a smooth decaying sine at the random phase.
    a_cold = np.random.uniform(1.70, 1.90)
    a_ss   = np.random.uniform(1.45, 1.55)
    tau    = np.random.uniform(0.35, 0.50)
    amp = a_ss + (a_cold - a_ss) * np.exp(-t / tau)
    return amp * mains + 0.10 * nsc * np.random.normal(0.0, 0.1, samples)

X, y = [], []
for _ in range(NUM_SAMPLE):
    X.append(generate_signature("Microwave")); y.append(0)
    X.append(generate_signature("Heater"));    y.append(1)

X = np.array(X).reshape(-1, WINDOW, 1).astype(np.float32)
y = np.array(y).astype(np.float32)

# Stratified train/test split for an HONEST test accuracy (no sklearn dep).
def _strat_split(yy, frac=1.0 - TEST_FRAC):
    tr, te = [], []
    for cls in (0.0, 1.0):
        idx = np.where(yy == cls)[0]; np.random.shuffle(idx)
        k = int(frac * len(idx)); tr += list(idx[:k]); te += list(idx[k:])
    np.random.shuffle(tr); np.random.shuffle(te)
    return np.array(tr), np.array(te)
train_idx, test_idx = _strat_split(y)
X_train, y_train = X[train_idx], y[train_idx]
X_test,  y_test  = X[test_idx],  y[test_idx]
print(f"dataset: {len(X)} windows  | train {len(X_train)} | test {len(X_test)}")

# --------------------------------------------------------------------------- #
# 2. Build & train the 1D-CNN
# --------------------------------------------------------------------------- #
model = tf.keras.Sequential([
    tf.keras.layers.Conv1D(16, 3, activation="relu", input_shape=(WINDOW, 1)),
    tf.keras.layers.MaxPooling1D(2),
    tf.keras.layers.Flatten(),
    tf.keras.layers.Dense(16, activation="relu"),
    tf.keras.layers.Dense(1, activation="sigmoid"),
])
model.compile(optimizer="adam", loss="binary_crossentropy", metrics=["accuracy"])
history = model.fit(X_train, y_train, epochs=30, validation_split=0.2, verbose=1)

# --------------------------------------------------------------------------- #
# 3. Export INT8 quantized .tflite (for the report's quantization narrative)
# --------------------------------------------------------------------------- #
def representative_data_gen():
    for v in tf.data.Dataset.from_tensor_slices(X_train).batch(1).take(100):
        yield [tf.cast(v, tf.float32)]

converter = tf.lite.TFLiteConverter.from_keras_model(model)
converter.optimizations = [tf.lite.Optimize.DEFAULT]
converter.representative_dataset = representative_data_gen
converter.target_spec.supported_ops = [tf.lite.OpsSet.TFLITE_BUILTINS_INT8]
converter.inference_input_type  = tf.int8
converter.inference_output_type = tf.int8
tflite_int8 = converter.convert()

tflite_path = os.path.join(RESULTS_DIR, "model_quantized.tflite")
with open(tflite_path, "wb") as f:
    f.write(tflite_int8)

# Verify INT8 accuracy on the HELD-OUT TEST SET (honest evaluation — the prior
# build scored the training set, which is not a real generalisation measure).
interp = tf.lite.Interpreter(model_content=tflite_int8)
interp.allocate_tensors()
in_d  = interp.get_input_details()[0]
out_d = interp.get_output_details()[0]
in_scale, in_zp  = in_d["quantization"]
out_scale, out_zp = out_d["quantization"]
correct = 0
N_TEST = len(X_test)
for i in range(N_TEST):
    q = np.int8(X_test[i] / in_scale + in_zp).reshape(in_d["shape"])
    interp.set_tensor(in_d["index"], q)
    interp.invoke()
    out = interp.get_tensor(out_d["index"])
    pred = 1 if out[0][0] > out_zp else 0
    correct += int(pred == int(y_test[i]))
int8_acc = correct / N_TEST

# Float (pre-quantization) train + test accuracy for the report.
_, float_train_acc = model.evaluate(X_train, y_train, verbose=0)
_, float_test_acc  = model.evaluate(X_test,  y_test,  verbose=0)

with open(os.path.join(RESULTS_DIR, "verification_log.txt"), "w") as f:
    f.write(f"INT8 test accuracy (held-out): {int8_acc * 100:.2f}%  ({correct}/{N_TEST})\n")
    f.write(f"Float train accuracy : {float_train_acc * 100:.2f}%\n")
    f.write(f"Float test accuracy  : {float_test_acc * 100:.2f}%\n")
    f.write(f"Train/Test split     : {len(X_train)}/{len(X_test)} windows (stratified)\n")
    f.write(f"Dataset              : {len(X)} windows ({NUM_SAMPLE}/class), phase+noise jitter\n")
    f.write(f"INT8 tflite size     : {len(tflite_int8)} bytes\n")
    f.write(f"Input quant : scale={in_scale:.6f}  zero_point={in_zp}\n")
    f.write(f"Output quant: scale={out_scale:.6f} zero_point={out_zp}\n")

# Save plots for the report.
try:
    import matplotlib
    matplotlib.use("Agg")
    import matplotlib.pyplot as plt

    plt.figure(figsize=(10, 4))
    plt.subplot(1, 2, 1); plt.plot(X[0]); plt.title("Microwave — startup (inrush)")
    plt.subplot(1, 2, 2); plt.plot(X[1]); plt.title("Heater — startup (inrush)")
    plt.savefig(os.path.join(RESULTS_DIR, "signatures.png"))

    plt.figure()
    plt.plot(history.history["accuracy"], label="train")
    plt.plot(history.history["val_accuracy"], label="val")
    plt.title("Model accuracy"); plt.legend()
    plt.savefig(os.path.join(RESULTS_DIR, "accuracy_curve.png"))
    plt.close("all")
except Exception as e:  # pragma: no cover
    print(f"[warn] plots skipped: {e}")

# --------------------------------------------------------------------------- #
# 4. Wrap the INT8 .tflite as a flash C-array -> edge/src/model_tflite.h
# --------------------------------------------------------------------------- #
# The firmware #includes this header and feeds the byte array to the TFLM
# MicroInterpreter. Declared const + aligned(16) so the ESP32 linker maps it to
# flash (.rodata) and tensor-arena access is naturally aligned. Quantization
# scale/zero-point are read back from the FlatBuffer at runtime by the wrapper,
# so they are NOT baked into the C header.
with open(tflite_path, "rb") as f:
    tflite_bytes = f.read()

def bytes_to_c_array(data: bytes, per_line: int = 12) -> str:
    lines = []
    for i in range(0, len(data), per_line):
        chunk = ", ".join(f"0x{b:02x}" for b in data[i:i + per_line])
        lines.append(f"  {chunk},")
    return "\n".join(lines)

with open(HEADER_OUT, "w") as f:
    f.write("// Auto-generated INT8-quantized 1D-CNN (FlatBuffer, TFL3 magic).\n")
    f.write("// RIYADI H2A025002 — Final Project Track 3 (IoT Pertemuan 12)\n")
    f.write("// DO NOT edit by hand. Regenerate via: training/extract_weights.py\n")
    f.write("// The ESP32 firmware consumes g_model_tflite[] via the TFLM\n")
    f.write("// MicroInterpreter (see edge/src/main.cpp).\n\n")
    f.write("#pragma once\n")
    f.write("#include <stdint.h>\n\n")
    f.write("const unsigned char g_model_tflite[] __attribute__((aligned(16))) = {\n")
    f.write(bytes_to_c_array(tflite_bytes))
    f.write("\n};\n")
    f.write(f"const unsigned int g_model_tflite_len = {len(tflite_bytes)};\n")

# --------------------------------------------------------------------------- #
# 5. Repackage results zip (header + tflite + plots + log)
# --------------------------------------------------------------------------- #
with zipfile.ZipFile(ZIP_OUT, "w", zipfile.ZIP_DEFLATED) as z:
    z.write(HEADER_OUT, arcname="model_tflite.h")
    z.write(tflite_path, arcname="model_quantized.tflite")
    for fn in ("verification_log.txt", "signatures.png", "accuracy_curve.png"):
        p = os.path.join(RESULTS_DIR, fn)
        if os.path.exists(p):
            z.write(p, arcname=fn)

# --------------------------------------------------------------------------- #
# Summary
# --------------------------------------------------------------------------- #
keras_size = os.path.getsize(os.path.join(RESULTS_DIR, "model_quantized.tflite"))
print("\n============================================================")
print(" EXTRACTION COMPLETE")
print("============================================================")
print(f"  INT8 .tflite size : {keras_size} bytes")
print(f"  INT8 accuracy     : {int8_acc*100:.1f}% ({correct}/{N_TEST})")
print(f"  Input quant       : scale={in_scale:.6f} zp={in_zp}")
print(f"  Output quant      : scale={out_scale:.6f} zp={out_zp}")
print(f"  model_tflite.h    : {len(tflite_bytes)} bytes as g_model_tflite[]")
print(f"  Header written    : {HEADER_OUT}")
print(f"  Assets zip        : {ZIP_OUT}")
print("============================================================")
