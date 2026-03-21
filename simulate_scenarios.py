"""
Offline scenario simulator — generates CSV data and plots for all 6 scenarios.
Run: python simulate_scenarios.py
Outputs: scenario1.csv … scenario6.csv and scenario1.png … scenario6.png
"""

import random
import csv
import os
import numpy as np
import matplotlib.pyplot as plt
import matplotlib.patches as mpatches

random.seed(42)
np.random.seed(42)

# ── Plot style ────────────────────────────────────────────────────────────────
plt.rcParams.update({
    "figure.facecolor": "#0d1b2a",
    "axes.facecolor":   "#16213e",
    "axes.edgecolor":   "#8899aa",
    "axes.labelcolor":  "#8899aa",
    "xtick.color":      "#8899aa",
    "ytick.color":      "#8899aa",
    "text.color":       "white",
    "grid.color":       "#1a2a3a",
    "grid.linestyle":   "--",
    "grid.linewidth":   0.5,
    "lines.linewidth":  2.0,
    "legend.facecolor": "#16213e",
    "legend.edgecolor": "#8899aa",
    "legend.fontsize":  9,
})

OUT_DIR = os.path.dirname(__file__)


# ── Simple plant simulator (stand-alone, deterministic) ──────────────────────
def simulate(scenario: str, duration: int = 90):
    """
    Returns: lists of (time, discharge_p, recycle_p, buffer_p, vfd_speed)
    """
    dp  = 130.0
    rp  = 2.5
    bp  = 1.8
    vfd = 75.0
    fl  = 500.0
    running = True
    sensor_fault = False

    t_list, dp_list, rp_list, bp_list, vfd_list = [], [], [], [], []

    for t in range(duration):
        flow_delta = 0.0
        tank_push  = 0.0

        # ── scenario disturbances ─────────────────────────────────
        if scenario == "step_up":
            if t <= 6:
                fl = min(760.0, fl + 43.0)
                flow_delta = 18.0

        elif scenario == "step_down":
            if t <= 6:
                fl = max(220.0, fl - 47.0)
                flow_delta = -12.0

        elif scenario == "startup":
            running = True
            if t <= 12:
                vfd = min(75.0, vfd + 6.3)

        elif scenario == "shutdown":
            vfd = max(0.0, vfd - 8.0)
            if vfd <= 0.0:
                running = False

        elif scenario == "overpressure":
            tank_push = 1.2

        elif scenario == "sensor_fault":
            if t >= 20:
                sensor_fault = True

        # ── PID ───────────────────────────────────────────────────
        if running and not sensor_fault:
            err = 130.0 - dp
            vfd += err * 0.06 + flow_delta * 0.05
            vfd  = max(0.0, min(100.0, vfd))
        elif not running:
            vfd = max(0.0, vfd - 3.0)

        # ── plant response ────────────────────────────────────────
        if running:
            target = vfd * 1.73
            dp += (target - dp) * 0.12 + random.gauss(0, 0.35)
            dp  = max(0.0, dp)
        else:
            dp = max(0.0, dp - 2.0)

        # ── recycle / buffer ──────────────────────────────────────
        if tank_push > 0:
            rp = min(9.0, rp + tank_push)
            bp = min(9.0, bp + tank_push * 0.6)
        else:
            rp += (2.5 - rp) * 0.05 + random.gauss(0, 0.04)
            bp += (1.8 - bp) * 0.05 + random.gauss(0, 0.03)
        rp = max(0.3, min(9.0, rp))
        bp = max(0.3, min(9.0, bp))

        # ── overpressure protection ───────────────────────────────
        if rp >= 7.0:
            vfd = max(0.0, vfd - 25.0)
        if rp >= 7.5:
            running = False

        t_list.append(t)
        dp_list.append(None if sensor_fault else round(dp, 2))
        rp_list.append(round(rp, 2))
        bp_list.append(round(bp, 2))
        vfd_list.append(round(vfd, 2))

    return t_list, dp_list, rp_list, bp_list, vfd_list


# ── Scenario definitions ─────────────────────────────────────────────────────
SCENARIOS = [
    ("step_up",       "Scenario 1: Step Increase in Recycle Gas Flow",    90),
    ("step_down",     "Scenario 2: Step Decrease in Recycle Gas Flow",    90),
    ("startup",       "Scenario 3: Compressor Startup",                   60),
    ("shutdown",      "Scenario 4: Compressor Shutdown",                  60),
    ("overpressure",  "Scenario 5: Tank Overpressure Event",              70),
    ("sensor_fault",  "Scenario 6: Discharge Pressure Sensor Failure",    70),
]


def save_csv(fname, t, dp, rp, bp, vfd):
    path = os.path.join(OUT_DIR, fname)
    with open(path, "w", newline="") as f:
        w = csv.writer(f)
        w.writerow(["Time_s", "PT_DISCHARGE_psi", "PT_RECYCLE_TANK_psi", "PT_BUFFER_TANK_psi", "VFD_SPEED_pct"])
        for row in zip(t, dp, rp, bp, vfd):
            w.writerow(row)
    print(f"  Saved {fname}")


def plot_scenario(num, key, title, t, dp, rp, bp, vfd):
    fig, (ax1, ax2) = plt.subplots(2, 1, figsize=(11, 7), sharex=True,
                                   gridspec_kw={"height_ratios": [3, 1]})
    fig.suptitle(title, fontsize=13, fontweight="bold", color="white", y=0.98)

    # ── Pressure subplot ─────────────────────────────────────────
    # Mask None values for discharge
    t_arr  = np.array(t, dtype=float)
    dp_arr = np.array([v if v is not None else np.nan for v in dp], dtype=float)

    ax1.plot(t_arr, dp_arr, color="#4cc9f0", label="Discharge Pressure (psi)")
    ax1.plot(t_arr, rp,     color="#00ff88", linewidth=1.5, label="Recycle Tank (psi)")
    ax1.plot(t_arr, bp,     color="#ff9f43", linewidth=1.5, label="Buffer Tank (psi)")

    # Reference lines
    ax1.axhline(130,  color="#4cc9f0", linestyle="--", linewidth=1, alpha=0.7)
    ax1.axhline(143,  color="#ffd700", linestyle=":",  linewidth=1, alpha=0.7)
    ax1.axhline(117,  color="#ffd700", linestyle=":",  linewidth=1, alpha=0.7)
    ax1.axhline(6.5,  color="#ffd700", linestyle="--", linewidth=1, alpha=0.7)
    ax1.axhline(7.0,  color="#ff4444", linestyle="--", linewidth=1, alpha=0.7)

    ax1.text(t_arr[-1] + 0.5, 130,  "SP 130",  color="#4cc9f0", fontsize=8, va="center")
    ax1.text(t_arr[-1] + 0.5, 143,  "+10%",    color="#ffd700", fontsize=7, va="center")
    ax1.text(t_arr[-1] + 0.5, 117,  "−10%",    color="#ffd700", fontsize=7, va="center")
    ax1.text(t_arr[-1] + 0.5, 6.5,  "Alm 6.5", color="#ffd700", fontsize=8, va="center")
    ax1.text(t_arr[-1] + 0.5, 7.0,  "Max 7.0", color="#ff4444", fontsize=8, va="center")

    ax1.set_ylabel("Pressure (psi(g))", color="#8899aa")
    ax1.legend(loc="upper right", framealpha=0.5)
    ax1.grid(True)

    # Sensor fault shading
    if key == "sensor_fault":
        ax1.axvspan(20, t_arr[-1], alpha=0.12, color="#ff4444", label="Sensor fault window")
        ax1.text(22, max(filter(lambda x: not np.isnan(x), dp_arr), default=130) * 0.9,
                 "SENSOR FAULT\n(no signal)", color="#ff4444", fontsize=8)

    # Overpressure zone shading
    rp_arr = np.array(rp, dtype=float)
    ax1.fill_between(t_arr, 6.5, rp_arr, where=(rp_arr >= 6.5),
                     alpha=0.15, color="#ffd700", label="_warn zone")
    ax1.fill_between(t_arr, 7.0, rp_arr, where=(rp_arr >= 7.0),
                     alpha=0.2, color="#ff4444", label="_crit zone")

    # ── VFD subplot ──────────────────────────────────────────────
    ax2.fill_between(t_arr, vfd, alpha=0.4, color="#4cc9f0")
    ax2.plot(t_arr, vfd, color="#4cc9f0", linewidth=1.5)
    ax2.set_ylabel("VFD %", color="#8899aa")
    ax2.set_xlabel("Time (s)", color="#8899aa")
    ax2.set_ylim(0, 105)
    ax2.axhline(85, color="#ffd700", linestyle=":", linewidth=0.8, alpha=0.6)
    ax2.text(t_arr[-1] + 0.5, 85, "85%", color="#ffd700", fontsize=7, va="center")
    ax2.grid(True)

    plt.tight_layout(rect=[0, 0, 1, 0.97])
    fname = f"scenario{num}.png"
    path  = os.path.join(OUT_DIR, fname)
    plt.savefig(path, dpi=150, bbox_inches="tight")
    plt.close()
    print(f"  Saved {fname}")


# ── Main ──────────────────────────────────────────────────────────────────────
if __name__ == "__main__":
    print("Simulating all 6 scenarios…\n")
    for i, (key, title, dur) in enumerate(SCENARIOS, start=1):
        print(f"[{i}/6] {title}")
        t, dp, rp, bp, vfd = simulate(key, dur)
        save_csv(f"scenario{i}_{key}.csv", t, dp, rp, bp, vfd)
        plot_scenario(i, key, title, t, dp, rp, bp, vfd)
        print()
    print("Done. All CSVs and PNGs written to:", OUT_DIR)
