"""Live signal panel: calm score on top, raw EEG underneath.

Needs `muselsl stream` and `py/muse_bridge.py` running. The calm score and its
parts come from the bridge over OSC (port 9001); the EEG traces come
straight from the LSL stream.

    python py/muse_panel.py
"""

import argparse
import collections
import threading
import time

import matplotlib

matplotlib.use("TkAgg")
import matplotlib.pyplot as plt
import numpy as np
from matplotlib.animation import FuncAnimation
from pylsl import StreamInlet, resolve_byprop
from pythonosc.dispatcher import Dispatcher
from pythonosc.osc_server import ThreadingOSCUDPServer

EEG_NAMES = ["TP9", "AF7", "AF8", "TP10"]
EEG_SECONDS = 5.0
EEG_SPACING_UV = 200.0
HISTORY_SECONDS = 120.0
REFRESH_SECONDS = 0.1

PARTS = [
    ("calm_eeg", "EEG  alpha/beta", "#4c9be8"),
    ("calm_still", "stillness", "#58b368"),
    ("calm_quiet", "quiet waveform", "#e8a23c"),
    ("calm_blink", "no blinks", "#d46a9f"),
]


def main():
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--port", type=int, default=9001, help="OSC port the bridge sends panel data to")
    args = parser.parse_args()

    latest = {}
    dispatcher = Dispatcher()
    dispatcher.set_default_handler(lambda address, *values: latest.__setitem__(address.lstrip("/"), values[0]))
    server = ThreadingOSCUDPServer(("127.0.0.1", args.port), dispatcher)
    threading.Thread(target=server.serve_forever, daemon=True).start()

    streams = resolve_byprop("type", "EEG", timeout=5)
    inlet = StreamInlet(streams[0], max_chunklen=12) if streams else None
    srate = inlet.info().nominal_srate() if inlet else 256.0
    eeg = np.zeros((int(EEG_SECONDS * srate), len(EEG_NAMES)))
    eeg_time = np.arange(-len(eeg), 0) / srate

    history = collections.deque(maxlen=int(HISTORY_SECONDS / REFRESH_SECONDS))

    plt.style.use("dark_background")
    figure, (calm_axis, eeg_axis) = plt.subplots(
        2, 1, figsize=(10, 7), gridspec_kw={"height_ratios": [3, 2]}
    )
    figure.canvas.manager.set_window_title("MuseSilk signal panel")

    calm_axis.set_ylim(0, 1)
    calm_axis.set_xlim(-HISTORY_SECONDS, 0)
    calm_axis.set_ylim(-0.03, 1.03)
    calm_axis.set_ylabel("0 = your active state   1 = your calm state")
    calm_axis.set_xlabel("seconds ago")
    part_lines = {
        key: calm_axis.plot([], [], color=color, linewidth=1, alpha=0.8, label=label)[0]
        for key, label, color in PARTS
    }
    calm_line = calm_axis.plot([], [], color="white", linewidth=3, label="calm")[0]
    calm_axis.legend(loc="upper left", fontsize=8, ncol=5, frameon=False)
    title = calm_axis.set_title("waiting for muse_bridge.py ...", fontsize=14, loc="left")

    eeg_axis.set_xlim(-EEG_SECONDS, 0)
    eeg_axis.set_ylim(-EEG_SPACING_UV, EEG_SPACING_UV * len(EEG_NAMES))
    eeg_axis.set_yticks([EEG_SPACING_UV * i for i in range(len(EEG_NAMES))])
    eeg_axis.set_yticklabels(reversed(EEG_NAMES))
    eeg_axis.set_xlabel("seconds ago")
    eeg_lines = [eeg_axis.plot(eeg_time, np.zeros(len(eeg)), linewidth=0.8)[0] for _ in EEG_NAMES]
    if inlet is None:
        eeg_axis.set_title("no EEG stream found (start muselsl stream)", fontsize=10, loc="left")
    figure.tight_layout()

    def update(_frame):
        nonlocal eeg
        now = time.time()

        if "calm" in latest:
            history.append((now, latest["calm"], *(latest.get(key, np.nan) for key, _, _ in PARTS)))
            data = np.array(history)
            seconds_ago = data[:, 0] - now
            calm_line.set_data(seconds_ago, data[:, 1])
            for index, (key, _, _) in enumerate(PARTS):
                part_lines[key].set_data(seconds_ago, data[:, 2 + index])
            step = latest.get("calibrating", 0.0)
            if step >= 2.5:
                title.set_text("calibration starts in a few seconds: get ready")
            elif step >= 1.5:
                title.set_text("calibrating 2/2: be calm (sit still, relax your face, soften your gaze)")
            elif step >= 0.5:
                title.set_text("calibrating 1/2: be active (look around, blink, move, tense your face)")
            else:
                quality = latest.get("quality", float("nan"))
                title.set_text(f"calm {latest['calm']:.2f}      signal quality {quality:.0%}")

        if inlet is not None:
            chunk, _ = inlet.pull_chunk(timeout=0.0)
            if chunk:
                new = np.asarray(chunk)[-len(eeg):, : len(EEG_NAMES)]
                eeg = np.vstack([eeg, new])[-len(eeg):]
            centered = eeg - np.median(eeg, axis=0)
            for index, line in enumerate(eeg_lines):
                # First channel at the top, like the tick labels.
                offset = EEG_SPACING_UV * (len(EEG_NAMES) - 1 - index)
                line.set_ydata(centered[:, index] + offset)

        return [calm_line, title, *part_lines.values(), *eeg_lines]

    animation = FuncAnimation(figure, update, interval=int(REFRESH_SECONDS * 1000), cache_frame_data=False)
    plt.show()
    del animation
    server.shutdown()


if __name__ == "__main__":
    main()
