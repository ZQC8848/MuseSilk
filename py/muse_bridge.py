"""Muse 2 LSL -> OSC bridge for TouchDesigner.

Reads the EEG, ACC and GYRO streams that `muselsl stream` publishes, turns them
into a 0..1 calm score, and sends it to TouchDesigner's OSC In CHOP.

Run `muselsl stream --acc --gyro` first, then:

    python py/muse_bridge.py

After a few seconds to get ready it runs a two-step calibration, announced by
voice and in the terminal:
    1. active: look around, blink, move your head a little, tense your face
    2. calm:   sit still, relax your face, soften your gaze

The calm score is then anchored to those two states: about 0 when you are as
active as in step 1, about 1 when you are as calm as in step 2.

The score is a proxy built from four parts, each 0..1:
    calm_eeg    alpha / beta at the two sensors behind the ears
    calm_quiet  size of the raw EEG trace: small and smooth -> calmer; frowning
                and jaw tension make it large
    calm_blink  recent blinks, seen as spikes at the two forehead sensors: drops
                at once on a blink and recovers over a few seconds
    calm_still  head movement from the gyroscope

Each part starts from a fixed weight (BASE_WEIGHTS), scaled down as far as it
failed to tell your two states apart during calibration. Head movement is then
capped at STILL_MAX_SHARE of the total, so the score cannot turn into a motion
sensor.

OSC messages (one float each):
    /calm                              the combined score
    /calm_eeg /calm_quiet /calm_blink /calm_still  the four parts
    /calibrating                       3 while getting ready, 1 in the active step,
                                       2 in the calm step, then 0
    /alpha /theta /beta                relative power, share of the 1-30 Hz total
    /quality                           share of EEG channels judged clean
    /accx /accy /accz                  accelerometer, in g

Everything is sent twice: to TouchDesigner (--port) and to the signal panel
(--panel-port, see py/muse_panel.py).
"""

import argparse
import math
import subprocess
import time

import numpy as np
from pylsl import StreamInlet, resolve_byprop
from pythonosc.udp_client import SimpleUDPClient

BANDS = {"theta": (4.0, 8.0), "alpha": (8.0, 13.0), "beta": (13.0, 30.0)}
TOTAL_BAND = (1.0, 30.0)
EEG_CHANNELS = 4  # TP9, AF7, AF8, TP10; the 5th LSL channel is the unused AUX input
# The sensors behind the ears. Blinks barely reach them, unlike the forehead pair.
EAR_CHANNELS = [0, 3]
# A window whose peak-to-peak exceeds this is a blink, jaw clench or a loose electrode.
ARTIFACT_UV = 200.0

# Everything below is tuned for the fastest response that still gives a usable
# number. Movement and blinks show up in well under a second; the EEG part takes
# about two, because judging 8-30 Hz rhythms needs about a second of signal.
#
# Light smoothing of the combined score, rising and falling.
RISE_SECONDS = 0.4
FALL_SECONDS = 0.4
# A short window of 4 dry electrodes gives a jumpy band ratio; steady it a little.
EEG_SECONDS = 1.0
# The size of the raw trace is measured over this much EEG. It is the same thing
# the eye reads off the waveform display, and it needs no further smoothing.
QUIET_WINDOW_SECONDS = 0.5
# Head movement is measured over this much gyroscope data.
GYRO_WINDOW_SECONDS = 0.5
GYRO_OFFSET_SECONDS = 20.0

# The forehead sensors, where a blink shows up as a large spike.
FOREHEAD_CHANNELS = [1, 2]
# A blink is a forehead swing, within BLINK_WINDOW_SECONDS, that is larger than
# BLINK_UV and also BLINK_RATIO times that sensor's usual swing. The second test
# keeps a poorly seated, noisy sensor from reading as constant blinking.
BLINK_UV = 75.0
BLINK_RATIO = 2.5
BLINK_WINDOW_SECONDS = 0.3
# The usual swing of each forehead sensor is tracked with this time constant.
BLINK_USUAL_SECONDS = 10.0
# Samples averaged before measuring the swing, to take out mains hum.
BLINK_SMOOTH_SAMPLES = 8
# One blink is not counted twice.
BLINK_REFRACTORY_SECONDS = 0.5
# Each blink adds 1 to the blink level, which then fades with this time constant.
BLINK_DECAY_SECONDS = 3.0

# Starting weight of each part, before calibration scales it.
BASE_WEIGHTS = {"eeg": 0.35, "quiet": 0.2, "blink": 0.25, "still": 0.2}
# Head movement never makes up more than this share of the score.
STILL_MAX_SHARE = 0.3

# Calibration steps: (name, /calibrating value, seconds, spoken prompt).
# Only the "active" and "calm" steps are measured.
STEPS = [
    ("ready", 3.0, 6.0, "Calibration starts in a few seconds. Get ready."),
    ("active", 1.0, 15.0, "Be active for 15 seconds. Look around, blink, move your head a little, tense your face."),
    ("calm", 2.0, 20.0, "Now be calm for 20 seconds. Sit still, relax your face, soften your gaze."),
]
# Dropped from the start of each step while you change over.
SETTLE_SECONDS = 4.0
# Which way each part is expected to move when you calm down.
HIGHER_WHEN_CALM = {"eeg": True, "quiet": False, "blink": False, "still": False}
# A part needs to separate the two states by at least this much (in spreads) to count fully.
FULL_WEIGHT_SEPARATION = 2.0


def band_powers(window, srate):
    """Relative band power per channel.

    window: array of shape (samples, channels), in microvolts.
    Returns {band: array of shape (channels,)}, each a share of the 1-30 Hz power.
    """
    centered = window - window.mean(axis=0)
    tapered = centered * np.hanning(len(window))[:, None]
    power = np.abs(np.fft.rfft(tapered, axis=0)) ** 2
    freqs = np.fft.rfftfreq(len(window), d=1.0 / srate)

    def band(lo, hi):
        return power[(freqs >= lo) & (freqs < hi)].sum(axis=0)

    total = band(*TOTAL_BAND)
    total[total == 0] = np.nan
    return {name: band(lo, hi) / total for name, (lo, hi) in BANDS.items()}


class Anchor:
    """Maps one metric onto 0..1 between its calibrated active and calm levels."""

    def __init__(self, name):
        self.name = name
        self.samples = {"active": [], "calm": []}
        self.active = 0.0
        self.calm = 1.0
        self.weight = 0.0

    def add(self, step, value):
        self.samples[step].append(value)

    def finish(self):
        """Fixes the two levels and the weight. Returns how well the part separated them."""
        active, calm = np.asarray(self.samples["active"]), np.asarray(self.samples["calm"])
        self.active, self.calm = float(active.mean()), float(calm.mean())
        spread = math.sqrt((active.var() + calm.var()) / 2.0) or 1e-6
        separation = (self.calm - self.active) / spread
        if not HIGHER_WHEN_CALM[self.name]:
            separation = -separation
        # A part that moved the wrong way, or not at all, gets no say in the score.
        self.weight = BASE_WEIGHTS[self.name] * max(0.0, min(1.0, separation / FULL_WEIGHT_SEPARATION))
        return separation

    def score(self, value):
        span = self.calm - self.active
        if span == 0:
            return 0.5
        return max(0.0, min(1.0, (value - self.active) / span))


class RollingBuffer:
    def __init__(self, size, channels):
        self.size = size
        self.data = np.zeros((size, channels))
        self.filled = 0

    def push(self, chunk, channels):
        new = np.asarray(chunk)[-self.size:, :channels]
        self.data = np.vstack([self.data, new])[-self.size:]
        self.filled = min(self.size, self.filled + len(new))

    @property
    def full(self):
        return self.filled == self.size


class BlinkDetector:
    """Blink level from the forehead sensors: +1 per blink, fading afterwards."""

    def __init__(self):
        self.level = 0.0
        self.usual = None
        self.last_blink = 0.0

    def update(self, forehead, tick, dt):
        """forehead: the last BLINK_WINDOW_SECONDS of the forehead channels, (samples, channels)."""
        box = np.ones(BLINK_SMOOTH_SAMPLES) / BLINK_SMOOTH_SAMPLES
        swing = np.array([np.ptp(np.convolve(channel, box, mode="valid")) for channel in forehead.T])
        if self.usual is None:
            self.usual = swing
        self.level *= math.exp(-dt / BLINK_DECAY_SECONDS)
        is_blink = bool(np.any((swing > BLINK_UV) & (swing > BLINK_RATIO * self.usual)))
        if is_blink and tick - self.last_blink > BLINK_REFRACTORY_SECONDS:
            self.level += 1.0
            self.last_blink = tick
        self.usual = self.usual + (swing - self.usual) * (1.0 - math.exp(-dt / BLINK_USUAL_SECONDS))
        return self.level


def cap_still(anchors):
    """Limits head movement to STILL_MAX_SHARE of the total weight."""
    if "still" not in anchors:
        return
    others = sum(anchor.weight for name, anchor in anchors.items() if name != "still")
    if others > 0:
        limit = others * STILL_MAX_SHARE / (1.0 - STILL_MAX_SHARE)
        anchors["still"].weight = min(anchors["still"].weight, limit)


def open_inlet(stream_type, timeout):
    streams = resolve_byprop("type", stream_type, timeout=timeout)
    if not streams:
        return None
    return StreamInlet(streams[0], max_chunklen=12)


def smooth(previous, target, dt, seconds):
    return previous + (target - previous) * (1.0 - math.exp(-dt / seconds))


def announce(text, voice):
    print(text)
    if voice:
        # Not waited for, so the data keeps flowing while the prompt is spoken.
        subprocess.Popen(["say", text])


def main():
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--host", default="127.0.0.1")
    parser.add_argument("--port", type=int, default=9000)
    parser.add_argument("--panel-port", type=int, default=9001, help="second OSC target, for muse_panel.py")
    parser.add_argument("--window", type=float, default=1.0, help="EEG analysis window in seconds")
    parser.add_argument("--rate", type=float, default=30.0, help="OSC updates per second")
    parser.add_argument("--no-voice", action="store_true", help="print the calibration prompts without speaking them")
    args = parser.parse_args()
    voice = not args.no_voice

    print("Looking for the Muse EEG stream...")
    eeg = open_inlet("EEG", timeout=10)
    if eeg is None:
        raise SystemExit("No EEG stream found. Start `muselsl stream --acc --gyro` first.")
    srate = eeg.info().nominal_srate()
    acc = open_inlet("ACC", timeout=2)
    gyro = open_inlet("GYRO", timeout=2)
    print(
        f"EEG at {srate:.0f} Hz; accelerometer {'found' if acc else 'not found'}; "
        f"gyroscope {'found' if gyro else 'not found, stillness is left out of the score'}."
    )

    targets = [SimpleUDPClient(args.host, args.port), SimpleUDPClient(args.host, args.panel_port)]

    def send(address, value):
        for target in targets:
            target.send_message(address, value)

    eeg_buffer = RollingBuffer(int(args.window * srate), EEG_CHANNELS)
    gyro_buffer = None
    if gyro is not None:
        gyro_buffer = RollingBuffer(int(GYRO_WINDOW_SECONDS * gyro.info().nominal_srate()), 3)

    names = ["eeg", "quiet", "blink"] + (["still"] if gyro is not None else [])
    anchors = {name: Anchor(name) for name in names}
    gyro_offset = None
    blinks = BlinkDetector()
    step_index = -1  # -1 before calibration starts, len(STEPS) once it is done
    step_start = step_end = 0.0
    bands = {name: 0.0 for name in BANDS}
    eeg_ratio = None
    calm = 0.5
    last_tick = time.time()
    last_print = 0.0
    print(f"Sending OSC to {args.host}:{args.port} and :{args.panel_port} (Ctrl-C to stop).")

    while True:
        tick = time.time()
        dt = tick - last_tick
        last_tick = tick

        chunk, _ = eeg.pull_chunk(timeout=0.0)
        if chunk:
            eeg_buffer.push(chunk, EEG_CHANNELS)
        if gyro is not None:
            chunk, _ = gyro.pull_chunk(timeout=0.0)
            if chunk:
                gyro_buffer.push(chunk, 3)

        ready = eeg_buffer.full and (gyro_buffer is None or gyro_buffer.full)
        if ready:
            clean = np.ptp(eeg_buffer.data, axis=0) < ARTIFACT_UV
            quality = float(clean.mean())
            if clean.any():
                powers = band_powers(eeg_buffer.data[:, clean], srate)
                bands = {name: float(np.nanmean(values)) for name, values in powers.items()}
            # Alpha against beta, from the ear sensors when they are clean, since
            # blinks leak into the forehead pair. Theta is left out for the same
            # reason: a blink looks like a burst of theta.
            ears = [channel for channel in EAR_CHANNELS if clean[channel]]
            use = ears or [channel for channel in range(EEG_CHANNELS) if clean[channel]]
            if use:
                chosen = band_powers(eeg_buffer.data[:, use], srate)
                ratio = math.log(
                    max(float(np.nanmean(chosen["alpha"])), 1e-6) / max(float(np.nanmean(chosen["beta"])), 1e-6)
                )
                eeg_ratio = ratio if eeg_ratio is None else smooth(eeg_ratio, ratio, dt, EEG_SECONDS)
            # With no clean channel the previous EEG value is held, so a blink
            # does not make the visuals jump.

            recent = eeg_buffer.data[-int(QUIET_WINDOW_SECONDS * srate):]
            trace_size = float(np.mean(np.std(recent, axis=0)))

            forehead = eeg_buffer.data[-int(BLINK_WINDOW_SECONDS * srate):, FOREHEAD_CHANNELS]
            blink_level = blinks.update(forehead, tick, dt)

            metrics = {
                "eeg": eeg_ratio if eeg_ratio is not None else 0.0,
                "quiet": math.log(trace_size + 1.0),
                "blink": blink_level,
            }

            if gyro_buffer is not None:
                # Remove the sensor's constant offset, then take the movement left over.
                # The offset is tracked slowly, so a steady head turn still counts as movement.
                window_mean = gyro_buffer.data.mean(axis=0)
                if gyro_offset is None:
                    gyro_offset = window_mean
                gyro_offset = gyro_offset + (window_mean - gyro_offset) * (1.0 - math.exp(-dt / GYRO_OFFSET_SECONDS))
                centered = gyro_buffer.data - gyro_offset
                movement = float(np.sqrt((centered ** 2).sum(axis=1).mean()))
                metrics["still"] = math.log(movement + 0.1)

            calibrating = step_index < len(STEPS)
            if calibrating and tick >= step_end:
                step_index += 1
                if step_index < len(STEPS):
                    _, _, seconds, prompt = STEPS[step_index]
                    step_start, step_end = tick, tick + seconds
                    announce(prompt, voice)
                else:
                    calibrating = False
                    separations = {name: anchors[name].finish() for name in names}
                    cap_still(anchors)
                    total = sum(anchor.weight for anchor in anchors.values())
                    if total == 0:
                        print("No part separated the two states. Using the starting weights; recalibrate.")
                        for name in names:
                            anchors[name].weight = BASE_WEIGHTS[name]
                        total = sum(anchor.weight for anchor in anchors.values())
                    print("Calibration result (active -> calm, share of the score):")
                    for name in names:
                        anchor = anchors[name]
                        print(
                            f"  {name:5s} {anchor.active:6.2f} -> {anchor.calm:6.2f}   "
                            f"separation {separations[name]:5.1f}   share {anchor.weight / total:4.0%}"
                        )
                    announce("Calibration done. The calm score is live.", voice)

            if calibrating:
                step_name = STEPS[step_index][0]
                if step_name in ("active", "calm") and tick - step_start >= SETTLE_SECONDS:
                    for name in names:
                        anchors[name].add(step_name, metrics[name])
                parts = {name: 0.5 for name in names}
            else:
                parts = {name: anchors[name].score(metrics[name]) for name in names}
                weight = sum(anchors[name].weight for name in names)
                target = sum(anchors[name].weight * parts[name] for name in names) / weight
                calm = smooth(calm, target, dt, RISE_SECONDS if target > calm else FALL_SECONDS)

            send("/calm", calm)
            send("/calibrating", STEPS[step_index][1] if calibrating else 0.0)
            for name, value in parts.items():
                send(f"/calm_{name}", value)
            for name, value in bands.items():
                send(f"/{name}", value)
            send("/quality", quality)

            if tick - last_print > 1.0:
                last_print = tick
                if calibrating:
                    print(f"  {STEPS[step_index][0]}... {max(0.0, step_end - tick):3.0f} s left")
                else:
                    detail = "  ".join(f"{name} {value:.2f}" for name, value in parts.items())
                    print(f"calm {calm:.2f}   ({detail})")

        if acc is not None:
            samples, _ = acc.pull_chunk(timeout=0.0)
            if samples:
                x, y, z = samples[-1][:3]
                send("/accx", float(x))
                send("/accy", float(y))
                send("/accz", float(z))

        time.sleep(max(0.0, 1.0 / args.rate - (time.time() - tick)))


if __name__ == "__main__":
    try:
        main()
    except KeyboardInterrupt:
        print("\nStopped.")
