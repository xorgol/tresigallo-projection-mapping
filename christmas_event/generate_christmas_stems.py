"""Offline synthesizer for 6 seamlessly looping 48 kHz 24-bit Christmas WAV stems.

Generates warm, musical mono stems ready for Plogue Bidule / IEM MultiEncoder
and the browser's Web Audio 3D HRTF preview. Uses equal-power overlap-add tail
wrapping so every stem loops seamlessly without clicks or abrupt decay cuts.
"""

from enum import Enum
from pathlib import Path
import struct
import wave
from typing import Callable, List, Tuple

import numpy as np


AUDIO_DIR = Path(__file__).resolve().parent / "audio"
SAMPLE_RATE = 48000
BIT_DEPTH_BYTES = 3
MONO_CHANNELS = 1
PCM_24BIT_SCALE = (1 << 23) - 1

CROSSFADE_DURATION_SEC = 2.0
TARGET_PEAK_LINEAR = 0.7079  # -3.0 dBFS headroom
EPSILON = 1e-12


class LoopEnvelopeMode(Enum):
    """Controls how tail wrap-around blends at the loop boundary."""

    OVERLAP_ADD = "overlap_add"
    EQUAL_POWER_CROSSFADE = "equal_power_crossfade"


def _write_wav_24bit_mono(path: Path, samples: np.ndarray) -> None:
    """Normalize safely and write a 48 kHz 24-bit little-endian mono PCM WAV."""
    peak = float(np.max(np.abs(samples)))
    if peak > EPSILON:
        scaled = samples * (TARGET_PEAK_LINEAR / peak)
    else:
        scaled = samples

    clipped = np.clip(scaled, -0.999, 0.999)
    ints = np.round(clipped * PCM_24BIT_SCALE).astype(np.int32)

    # Pack 32-bit signed integers as 24-bit little-endian triplets.
    raw_bytes = ints.astype("<i4").view(np.uint8).reshape(-1, 4)[:, :3].tobytes()

    path.parent.mkdir(parents=True, exist_ok=True)
    with wave.open(str(path), "wb") as wav_file:
        wav_file.setnchannels(MONO_CHANNELS)
        wav_file.setsampwidth(BIT_DEPTH_BYTES)
        wav_file.setframerate(SAMPLE_RATE)
        wav_file.writeframes(raw_bytes)


def _wrap_loop(
    signal: np.ndarray,
    loop_samples: int,
    mode: LoopEnvelopeMode,
) -> np.ndarray:
    """Fold excess tail samples into the start of the loop for click-free repetition."""
    out = signal[:loop_samples].copy()
    tail = signal[loop_samples:]
    overlap = min(len(tail), loop_samples)
    if overlap <= 0:
        return out

    if mode == LoopEnvelopeMode.OVERLAP_ADD:
        out[:overlap] += tail[:overlap]
        return out

    # Equal-power crossfade across the overlap window for continuous noise/pads.
    t = np.linspace(0.0, 0.5 * np.pi, overlap, dtype=np.float64)
    fade_in = np.sin(t)
    fade_out = np.cos(t)
    out[:overlap] = out[:overlap] * fade_in + tail[:overlap] * fade_out
    return out


def _fft_bandpass(
    signal: np.ndarray, low_hz: float, high_hz: float
) -> np.ndarray:
    """Apply a smooth frequency-domain bandpass filter."""
    n = len(signal)
    freqs = np.fft.rfftfreq(n, d=1.0 / SAMPLE_RATE)
    spec = np.fft.rfft(signal)

    low_gain = 0.5 * (1.0 + np.tanh((freqs - low_hz) / max(15.0, low_hz * 0.25)))
    high_gain = 0.5 * (1.0 - np.tanh((freqs - high_hz) / max(40.0, high_hz * 0.2)))
    return np.fft.irfft(spec * low_gain * high_gain, n=n)


def _midi_to_hz(midi_note: float) -> float:
    """Convert MIDI note number to frequency in Hz."""
    return 440.0 * (2.0 ** ((midi_note - 69.0) / 12.0))


def synthesize_sleigh_bells(rng: np.random.Generator) -> np.ndarray:
    """Synthesize festive rhythmic sleigh bell jingles (~24s)."""
    loop_sec = 24.0
    loop_samples = int(loop_sec * SAMPLE_RATE)
    total_samples = loop_samples + int(CROSSFADE_DURATION_SEC * SAMPLE_RATE)
    buf = np.zeros(total_samples, dtype=np.float64)

    # Festive 120 BPM swing pattern (eighth-note clusters with subtle accents).
    beat_sec = 0.5
    sub_steps = [0.0, 0.27, 0.5, 0.77, 1.0, 1.27, 1.5, 1.77]
    bar_sec = 2.0
    num_bars = int(loop_sec / bar_sec)

    jingle_ratios = np.array([1.0, 1.38, 1.71, 2.13, 2.57, 3.09])

    for bar_idx in range(num_bars):
        for step_idx, offset in enumerate(sub_steps):
            jitter = float(rng.uniform(-0.008, 0.008))
            onset_sec = bar_idx * bar_sec + offset + jitter
            if onset_sec < 0.0 or onset_sec >= loop_sec:
                continue

            start = int(onset_sec * SAMPLE_RATE)
            accent = 1.0 if step_idx in (0, 4) else (0.72 if step_idx in (2, 6) else 0.45)

            # Each shake triggers 3-5 tiny overlapping metallic pellet hits.
            pellet_count = 4 if accent > 0.6 else 3
            for p_idx in range(pellet_count):
                p_start = start + int((p_idx * 0.011 + rng.uniform(0.0, 0.009)) * SAMPLE_RATE)
                dur_sec = float(rng.uniform(0.18, 0.34))
                n_hit = int(dur_sec * SAMPLE_RATE)
                if p_start + n_hit >= total_samples:
                    continue

                t = np.arange(n_hit, dtype=np.float64) / SAMPLE_RATE
                base_hz = float(rng.uniform(2150.0, 2950.0))
                partials = np.zeros(n_hit, dtype=np.float64)
                for r_idx, ratio in enumerate(jingle_ratios):
                    decay = 14.0 + r_idx * 5.5
                    partials += (
                        (0.75 ** r_idx)
                        * np.sin(2.0 * np.pi * base_hz * ratio * t + rng.uniform(0, 6.28))
                        * np.exp(-decay * t)
                    )

                shaker = _fft_bandpass(rng.standard_normal(n_hit), 4200.0, 11500.0)
                shaker *= np.exp(-38.0 * t)
                attack = 1.0 - np.exp(-420.0 * t)
                hit = attack * (0.65 * partials + 0.35 * shaker) * accent * 0.25
                buf[p_start : p_start + n_hit] += hit

    return _wrap_loop(buf, loop_samples, LoopEnvelopeMode.OVERLAP_ADD)


def synthesize_fireplace(rng: np.random.Generator) -> np.ndarray:
    """Synthesize warm crackling hearth rumble and randomized wood pops (~28s)."""
    loop_sec = 28.0
    loop_samples = int(loop_sec * SAMPLE_RATE)
    total_samples = loop_samples + int(CROSSFADE_DURATION_SEC * SAMPLE_RATE)

    t = np.arange(total_samples, dtype=np.float64) / SAMPLE_RATE

    # Warm hearth rumble + steady ember hiss.
    raw_noise_low = rng.standard_normal(total_samples)
    hearth_rumble = _fft_bandpass(raw_noise_low, 45.0, 260.0)
    hearth_mod = 0.72 + 0.28 * np.sin(2.0 * np.pi * 0.23 * t) * np.sin(2.0 * np.pi * 0.61 * t)
    hearth = hearth_rumble * hearth_mod * 1.35

    raw_noise_mid = rng.standard_normal(total_samples)
    flame_bed = _fft_bandpass(raw_noise_mid, 380.0, 2600.0)
    flame_mod = 0.65 + 0.35 * np.sin(2.0 * np.pi * 0.47 * t + 1.2)
    flame = flame_bed * flame_mod * 0.42

    buf = hearth + flame

    # Randomized crisp wood crackles and pops across the loop.
    crackle_count = 165
    for _ in range(crackle_count):
        onset = int(rng.uniform(0.05, loop_sec - 0.1) * SAMPLE_RATE)
        is_pop = rng.random() < 0.28
        dur = int((0.022 if is_pop else 0.008) * SAMPLE_RATE)
        if onset + dur >= total_samples:
            continue

        tc = np.arange(dur, dtype=np.float64) / SAMPLE_RATE
        freq = float(rng.uniform(900.0, 2400.0) if is_pop else rng.uniform(2800.0, 7200.0))
        decay = float(rng.uniform(110.0, 220.0) if is_pop else rng.uniform(320.0, 620.0))
        amp = float(rng.uniform(0.35, 0.95) if is_pop else rng.uniform(0.15, 0.52))
        burst = (
            np.sin(2.0 * np.pi * freq * tc) * 0.55
            + rng.standard_normal(dur) * 0.45
        ) * np.exp(-decay * tc)
        buf[onset : onset + dur] += burst * amp

    return _wrap_loop(buf, loop_samples, LoopEnvelopeMode.EQUAL_POWER_CROSSFADE)


def synthesize_church_carillon(rng: np.random.Generator) -> np.ndarray:
    """Synthesize resonant tubular church bells playing a serene Christmas motif (~32s)."""
    loop_sec = 32.0
    loop_samples = int(loop_sec * SAMPLE_RATE)
    tail_sec = 4.5
    total_samples = loop_samples + int(tail_sec * SAMPLE_RATE)
    buf = np.zeros(total_samples, dtype=np.float64)

    # Peaceful bell phrase in G major / E minor (MIDI notes, time in seconds, velocity).
    melody: List[Tuple[int, float, float]] = [
        (67, 0.2, 0.85), (71, 1.4, 0.78), (74, 2.6, 0.90), (72, 4.2, 0.75),
        (71, 5.4, 0.82), (69, 6.8, 0.72), (67, 8.2, 0.88),
        (74, 10.6, 0.86), (76, 11.8, 0.80), (79, 13.0, 0.95), (78, 14.6, 0.78),
        (74, 16.0, 0.84), (71, 17.6, 0.76), (72, 19.2, 0.80),
        (69, 21.4, 0.82), (71, 22.8, 0.76), (74, 24.2, 0.88), (72, 25.8, 0.75),
        (71, 27.2, 0.80), (67, 29.0, 0.92),
    ]

    bell_partials: List[Tuple[float, float, float]] = [
        (0.5, 0.45, 0.45),   # Hum
        (1.0, 1.00, 0.65),   # Prime
        (1.2, 0.55, 0.85),   # Minor 3rd tierce
        (1.5, 0.38, 1.05),   # Quint
        (2.0, 0.75, 1.25),   # Nominal
        (2.76, 0.30, 1.95),  # Superquint
        (4.07, 0.16, 2.90),  # Upper partial
    ]

    dur_samples = int(tail_sec * SAMPLE_RATE)
    t = np.arange(dur_samples, dtype=np.float64) / SAMPLE_RATE
    attack = 1.0 - np.exp(-160.0 * t)

    for midi, onset_sec, vel in melody:
        start = int(onset_sec * SAMPLE_RATE)
        f0 = _midi_to_hz(midi)
        note = np.zeros(dur_samples, dtype=np.float64)

        for ratio, amp, decay in bell_partials:
            detune = 1.0 + float(rng.uniform(-0.0008, 0.0008))
            note += (
                amp
                * np.sin(2.0 * np.pi * f0 * ratio * detune * t)
                * np.exp(-decay * t)
            )

        # Subtle metallic clapper transient.
        clapper = _fft_bandpass(rng.standard_normal(dur_samples), 1800.0, 5200.0)
        clapper *= np.exp(-95.0 * t) * 0.18
        buf[start : start + dur_samples] += attack * (note * 0.25 + clapper) * vel

    return _wrap_loop(buf, loop_samples, LoopEnvelopeMode.OVERLAP_ADD)


def synthesize_music_box(rng: np.random.Generator) -> np.ndarray:
    """Synthesize delicate celesta / music-box arpeggios (~24s)."""
    loop_sec = 24.0
    loop_samples = int(loop_sec * SAMPLE_RATE)
    tail_sec = 2.2
    total_samples = loop_samples + int(tail_sec * SAMPLE_RATE)
    buf = np.zeros(total_samples, dtype=np.float64)

    # Twinkling arpeggiated Christmas lullaby progression (F - Dm - Bb - C7).
    chords = [
        [77, 81, 84, 89, 84, 81],
        [74, 77, 81, 86, 81, 77],
        [70, 74, 77, 82, 77, 74],
        [72, 76, 79, 84, 82, 79],
    ]
    step_sec = 0.375  # 6 steps = 2.25s? Better: 0.5s * 6 = 3.0s per chord -> 8 chords = 24s!
    step_sec = 0.5

    dur_samples = int(tail_sec * SAMPLE_RATE)
    t = np.arange(dur_samples, dtype=np.float64) / SAMPLE_RATE
    attack = 1.0 - np.exp(-550.0 * t)

    for cycle in range(2):
        for c_idx, chord in enumerate(chords):
            for s_idx, midi in enumerate(chord):
                onset_sec = (cycle * len(chords) * len(chord) + c_idx * len(chord) + s_idx) * step_sec
                onset_sec += float(rng.uniform(-0.004, 0.004))
                if onset_sec < 0.0 or onset_sec >= loop_sec:
                    continue

                start = int(onset_sec * SAMPLE_RATE)
                f0 = _midi_to_hz(midi)
                vel = 0.9 if s_idx in (0, 3) else 0.65

                tine = (
                    1.0 * np.sin(2.0 * np.pi * f0 * t) * np.exp(-2.6 * t)
                    + 0.32 * np.sin(2.0 * np.pi * f0 * 2.0 * t) * np.exp(-6.5 * t)
                    + 0.14 * np.sin(2.0 * np.pi * f0 * 3.98 * t) * np.exp(-18.0 * t)
                )
                pluck = _fft_bandpass(rng.standard_normal(dur_samples), 3200.0, 9000.0)
                pluck *= np.exp(-140.0 * t) * 0.12
                buf[start : start + dur_samples] += attack * (tine * 0.28 + pluck) * vel

    return _wrap_loop(buf, loop_samples, LoopEnvelopeMode.OVERLAP_ADD)


def synthesize_winter_wind(rng: np.random.Generator) -> np.ndarray:
    """Synthesize nocturnal winter wind gusts with soft ice-crystal chimes (~28s)."""
    loop_sec = 28.0
    loop_samples = int(loop_sec * SAMPLE_RATE)
    total_samples = loop_samples + int(CROSSFADE_DURATION_SEC * SAMPLE_RATE)

    t = np.arange(total_samples, dtype=np.float64) / SAMPLE_RATE
    noise_a = _fft_bandpass(rng.standard_normal(total_samples), 160.0, 620.0)
    noise_b = _fft_bandpass(rng.standard_normal(total_samples), 520.0, 1450.0)

    # Slow organic gust envelopes.
    gust_a = 0.55 + 0.45 * np.sin(2.0 * np.pi * (2.0 / loop_sec) * t + 0.4)
    gust_b = 0.35 + 0.65 * np.sin(2.0 * np.pi * (3.0 / loop_sec) * t + 1.8) ** 2
    whistle = (
        np.sin(2.0 * np.pi * (410.0 + 45.0 * np.sin(2.0 * np.pi * 0.18 * t)) * t)
        * gust_b
        * 0.035
    )
    buf = noise_a * gust_a * 0.75 + noise_b * gust_b * 0.48 + whistle

    # Sparse crystalline pentatonic chimes blown by the breeze.
    chime_notes = [84, 86, 88, 91, 93, 96]
    chime_dur = int(2.6 * SAMPLE_RATE)
    tc = np.arange(chime_dur, dtype=np.float64) / SAMPLE_RATE
    chime_attack = 1.0 - np.exp(-180.0 * tc)

    for idx in range(14):
        onset_sec = 1.0 + idx * 1.9 + float(rng.uniform(-0.35, 0.35))
        if onset_sec >= loop_sec - 0.3:
            continue
        start = int(onset_sec * SAMPLE_RATE)
        f0 = _midi_to_hz(chime_notes[int(rng.integers(0, len(chime_notes)))])
        chime = (
            np.sin(2.0 * np.pi * f0 * tc) * np.exp(-1.9 * tc)
            + 0.25 * np.sin(2.0 * np.pi * f0 * 2.41 * tc) * np.exp(-5.0 * tc)
        )
        buf[start : start + chime_dur] += chime_attack * chime * 0.10

    return _wrap_loop(buf, loop_samples, LoopEnvelopeMode.EQUAL_POWER_CROSSFADE)


def synthesize_choir_pad(rng: np.random.Generator) -> np.ndarray:
    """Synthesize lush warm angelic choir pad with integer-cycle loop alignment (~32s)."""
    loop_sec = 32.0
    loop_samples = int(loop_sec * SAMPLE_RATE)
    total_samples = loop_samples + int(CROSSFADE_DURATION_SEC * SAMPLE_RATE)

    t = np.arange(total_samples, dtype=np.float64) / SAMPLE_RATE
    buf = np.zeros(total_samples, dtype=np.float64)

    # Four lush cathedral chords across 32s (8s each): Cmaj9 -> Am9 -> Fmaj7 -> G6sus4.
    chords = [
        [48, 60, 64, 67, 71, 74],
        [45, 57, 60, 64, 67, 71],
        [41, 57, 60, 64, 69, 72],
        [43, 55, 60, 62, 67, 71],
    ]
    chord_sec = 8.0
    fade_sec = 1.8

    for c_idx, chord in enumerate(chords):
        c_start_sec = c_idx * chord_sec - fade_sec * 0.5
        c_dur_sec = chord_sec + fade_sec
        start = max(0, int(c_start_sec * SAMPLE_RATE))
        n_c = min(total_samples - start, int(c_dur_sec * SAMPLE_RATE))
        if n_c <= 0:
            continue

        tc = np.arange(n_c, dtype=np.float64) / SAMPLE_RATE
        env = np.sin(np.pi * tc / c_dur_sec) ** 0.85

        chord_sig = np.zeros(n_c, dtype=np.float64)
        for v_idx, midi in enumerate(chord):
            f0 = _midi_to_hz(midi)
            vibrato = 1.0 + 0.0022 * np.sin(2.0 * np.pi * (4.6 + 0.25 * v_idx) * tc + v_idx)
            phase = 2.0 * np.pi * f0 * np.cumsum(vibrato) / SAMPLE_RATE

            # Warm "oo"/"ah" vocal formant harmonic weights.
            voice = (
                1.00 * np.sin(phase)
                + 0.42 * np.sin(2.0 * phase)
                + 0.22 * np.sin(3.0 * phase)
                + 0.10 * np.sin(4.0 * phase)
                + 0.05 * np.sin(5.0 * phase)
            )
            chord_sig += voice

        buf[start : start + n_c] += chord_sig * env * 0.08

    # Add gentle cathedral air shimmer.
    air = _fft_bandpass(rng.standard_normal(total_samples), 600.0, 2200.0) * 0.025
    buf += air

    return _wrap_loop(buf, loop_samples, LoopEnvelopeMode.EQUAL_POWER_CROSSFADE)


def main() -> None:
    """Synthesize all 6 seamless Christmas WAV stems into christmas_event/audio/."""
    rng = np.random.default_rng(seed=20261225)
    generators: List[Tuple[str, Callable[[np.random.Generator], np.ndarray]]] = [
        ("01_sleigh_bells.wav", synthesize_sleigh_bells),
        ("02_fireplace.wav", synthesize_fireplace),
        ("03_church_carillon.wav", synthesize_church_carillon),
        ("04_music_box.wav", synthesize_music_box),
        ("05_winter_wind.wav", synthesize_winter_wind),
        ("06_choir_pad.wav", synthesize_choir_pad),
    ]

    for filename, fn in generators:
        out_path = AUDIO_DIR / filename
        samples = fn(rng)
        _write_wav_24bit_mono(out_path, samples)
        dur = len(samples) / SAMPLE_RATE
        print(f"Generated {out_path.name} ({dur:.1f}s, {len(samples)} samples)", flush=True)


if __name__ == "__main__":
    main()
