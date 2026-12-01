"""Alert sounds the engine's tone list cannot make from plain sweeps: a crow's caw for a Flock camera.

The caw is synthesized here, sample by sample, so nothing recorded or licensed ships with the app: a harsh, buzzy
pulse train at a crow's pitch (about 550 Hz, falling a little through each call), with the rough period-doubling
that makes a caw sound hoarse, shaped by the formants of a crow's open beak. Three calls, the last one longest.

register() adds it to the engine's tones, so it can be picked for any alert kind like the others. No Qt here.
"""

import math

from quartermaster import tones

CROW = "crow"
CROW_VERSION = 3          # bump when the sound changes: tone_folder() hashes it, so an old copy is never played


def _biquad_bandpass(samples, rate, centre, q):
    """A two-pole band-pass (RBJ cookbook, constant peak gain), run over a list of floats."""
    w0 = 2 * math.pi * centre / rate
    alpha = math.sin(w0) / (2 * q)
    b0, b2 = alpha, -alpha
    a0, a1, a2 = 1 + alpha, -2 * math.cos(w0), 1 - alpha
    b0, b2, a1, a2 = b0 / a0, b2 / a0, a1 / a0, a2 / a0
    out = [0.0] * len(samples)
    x1 = x2 = y1 = y2 = 0.0
    for i, x in enumerate(samples):
        y = b0 * x + b2 * x2 - a1 * y1 - a2 * y2
        x2, x1, y2, y1 = x1, x, y1, y
        out[i] = y
    return out


def _caw(rate, ms, f_start, f_end, seed):
    """One call: a pulse train with jitter, every other pulse weaker (the hoarse edge), through three formants."""
    import random
    rnd = random.Random(seed)
    n = int(rate * ms / 1000)
    source = [0.0] * n
    phase, odd = 0.0, False
    for i in range(n):
        t = i / n
        # The pitch rises quickly at the start of a caw, then sags.
        f = f_start * (1 + 0.12 * math.sin(math.pi * min(1.0, t * 3))) * (f_end / f_start) ** t
        f *= 1 + rnd.uniform(-0.03, 0.03)
        phase += f / rate
        if phase >= 1.0:
            phase -= 1.0
            odd = not odd
        # A sawtooth (bright, buzzy), every second period quieter: the subharmonic roughness of a crow.
        saw = 2 * phase - 1
        source[i] = saw * (0.55 if odd else 1.0) + rnd.uniform(-0.35, 0.35)
    voiced = [0.0] * n
    for centre, q, gain in ((1150, 4.0, 1.0), (1750, 5.0, 0.8), (2900, 6.0, 0.45)):
        band = _biquad_bandpass(source, rate, centre, q)
        for i in range(n):
            voiced[i] += band[i] * gain
    # Envelope: a hard start, a held middle with a slight wobble, and a fall at the end.
    attack, release = int(rate * 0.018), int(rate * 0.12)
    peak = max(1e-9, max(abs(v) for v in voiced))
    out = []
    for i, v in enumerate(voiced):
        env = min(1.0, i / max(1, attack)) * min(1.0, (n - i) / max(1, release))
        env *= 0.85 + 0.15 * math.sin(2 * math.pi * 23 * i / rate)
        out.append(v / peak * env)
    return out


def crow_samples(rate=tones.RATE):
    """Three caws as floats in -1..1 at rate: two short and a longer, lower one, like a crow calling a warning."""
    parts = []
    for ms, f0, f1, gap, seed in ((340, 600, 520, 170, 1), (330, 590, 505, 190, 2), (430, 570, 470, 0, 3)):
        parts.extend(_caw(rate, ms, f0, f1, seed))
        parts.extend([0.0] * int(rate * gap / 1000))
    top = max(1e-9, max(abs(v) for v in parts))
    return [v / top for v in parts]


_engine_render = tones.render


def render(tone, volume="high"):
    """tones.render, with the crow added. The other tones are the engine's own."""
    if tone != CROW:
        return _engine_render(tone, volume)
    import numpy as np
    peak = 32767 * tones.VOLUMES.get(volume, tones.VOLUMES["high"])
    samples = np.asarray(crow_samples(tones.RATE), dtype=float)
    return np.clip(samples * peak, -32767, 32767).astype("<i2")


def register():
    """Add the crow to the tones on offer. Safe to call more than once."""
    # The segments say nothing to the engine's renderer; render() above makes the sound. They are there so that the
    # tone list hashes to a new folder when the sound changes.
    tones.TONES[CROW] = ("Crow caw", [(0, 0, 1180, "crow", CROW_VERSION, "lin")])
    if CROW not in tones.ORDER:
        tones.ORDER = (CROW,) + tuple(tones.ORDER)
    tones.render = render
