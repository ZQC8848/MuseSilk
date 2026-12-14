"""Eyes-open vs eyes-closed alpha test with spoken cues.

Checks whether closing your eyes raises alpha power, without needing to watch
the screen. Needs `muselsl stream` running. macOS only (uses the `say` command).

    python py/alpha_test.py
"""

import subprocess
import time

import numpy as np
from pylsl import StreamInlet, resolve_byprop

from muse_bridge import ARTIFACT_UV, EEG_CHANNELS, band_powers

OPEN_SECONDS = 15
CLOSED_SECONDS = 20
SETTLE_SECONDS = 3  # dropped from the start of each phase while the eyes settle
WINDOW_SECONDS = 2.0


def say(text):
    subprocess.run(["say", text], check=False)


def record(inlet, seconds):
    inlet.flush()
    samples = []
    end = time.time() + seconds
    while time.time() < end:
        chunk, _ = inlet.pull_chunk(timeout=0.2)
        if chunk:
            samples.extend(chunk)
    return np.asarray(samples)[:, :EEG_CHANNELS]


def alpha_per_window(data, srate):
    """Alpha share for each clean, non-overlapping window. Returns (values, windows_total)."""
    size = int(WINDOW_SECONDS * srate)
    data = data[int(SETTLE_SECONDS * srate):]
    values = []
    total = len(data) // size
    for i in range(total):
        window = data[i * size:(i + 1) * size]
        clean = np.ptp(window, axis=0) < ARTIFACT_UV
        if clean.any():
            values.append(float(np.nanmean(band_powers(window[:, clean], srate)["alpha"])))
    return values, total


def main():
    streams = resolve_byprop("type", "EEG", timeout=10)
    if not streams:
        raise SystemExit("No EEG stream found. Start `muselsl stream` first.")
    inlet = StreamInlet(streams[0], max_chunklen=12)
    srate = inlet.info().nominal_srate()

    say("Keep your eyes open and look at the screen.")
    opened = record(inlet, OPEN_SECONDS)
    say("Now close your eyes and relax.")
    closed = record(inlet, CLOSED_SECONDS)
    say("Done. Open your eyes.")

    open_alpha, open_total = alpha_per_window(opened, srate)
    closed_alpha, closed_total = alpha_per_window(closed, srate)
    if not open_alpha or not closed_alpha:
        raise SystemExit("Too many artifacts to compare. Adjust the headband and try again.")

    open_mean, closed_mean = np.mean(open_alpha), np.mean(closed_alpha)
    print(f"Eyes open:   alpha {open_mean:.3f}  ({len(open_alpha)}/{open_total} clean windows)")
    print(f"Eyes closed: alpha {closed_mean:.3f}  ({len(closed_alpha)}/{closed_total} clean windows)")
    print(f"Ratio closed/open: {closed_mean / open_mean:.2f}")
    print("Per window, open:  ", " ".join(f"{v:.2f}" for v in open_alpha))
    print("Per window, closed:", " ".join(f"{v:.2f}" for v in closed_alpha))


if __name__ == "__main__":
    main()
