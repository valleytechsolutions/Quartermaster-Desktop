"""Alert sounds the engine's tone list cannot make from plain sweeps.

Every sound here is synthesized, sample by sample, so nothing recorded or licensed ships with the app:

- crow: a crow's caw for a Flock camera. A harsh, buzzy pulse train at a crow's pitch, with the rough period-doubling
  that makes a caw sound hoarse, shaped by the formants of a crow's open beak. Three calls, the last one longest.
- scream: one long "AAAAAAAA", a shouted "ah" held for two and a half seconds, with a voice crack.
- sonar, klaxon, radar, laser, owl, arcade: see each function.

register() adds them to the engine's tones, so any of them can be picked for any alert kind. No Qt here.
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


# The voices below are built with numpy, a whole sound at a time.

def _np():
    import numpy as np
    return np


def _fade(np, n, rate, attack_ms=4.0, release_ms=8.0):
    """An envelope of n samples that rises over attack_ms and falls over release_ms."""
    ramp = np.arange(n, dtype=float)
    a, r = max(1.0, rate * attack_ms / 1000.0), max(1.0, rate * release_ms / 1000.0)
    return np.minimum(1.0, np.minimum(ramp / a, (n - ramp) / r))


def _wander(np, n, rate, seed, every_ms=18.0):
    """Slow random drift in -1..1: the small unsteadiness of a real voice."""
    rng = np.random.default_rng(seed)
    step = max(1, int(rate * every_ms / 1000.0))
    knots = rng.uniform(-1.0, 1.0, n // step + 2)
    return np.interp(np.arange(n), np.arange(len(knots)) * step, knots)


def _voice(np, rate, f0, formants, tilt=1.0, rough=None, harmonics=40):
    """A sung or shouted vowel: harmonics of the pitch track f0 (Hz, one value per sample), each as loud as the
    formants (centre Hz, width Hz, gain) make it at its frequency. rough (0..1 per sample) adds the half-pitch
    harmonics of a voice pushed until it breaks up."""
    phase = 2 * math.pi * np.cumsum(f0) / rate
    out = np.zeros(len(f0))

    def colour(freq):
        gain = np.zeros(len(freq))
        for centre, width, level in formants:
            gain += level / (1.0 + ((freq - centre) / (width / 2.0)) ** 2)
        return np.where(freq < rate * 0.45, gain, 0.0)      # nothing above what the sample rate can carry

    for k in range(1, harmonics + 1):
        freq = f0 * k
        if float(freq.min()) > rate * 0.45:
            break
        out += np.sin(k * phase) * colour(freq) / k ** tilt
        if rough is not None:
            half = f0 * (k - 0.5)
            out += np.sin((k - 0.5) * phase) * colour(half) / (k - 0.5) ** tilt * rough
    return out


def _unit(np, samples):
    top = float(np.max(np.abs(samples))) if len(samples) else 0.0
    return samples / top if top > 0 else samples


def scream_samples(rate=tones.RATE):
    """AAAAAAAA: one long shouted "ah". The pitch jumps up as it starts, holds with a shake, cracks upward for a
    moment near the end and falls away."""
    np = _np()
    n = int(rate * 2.5)
    t = np.arange(n) / n
    pitch = np.interp(t, [0.0, 0.06, 0.16, 0.62, 0.66, 0.74, 0.78, 0.93, 1.0],
                      [250, 400, 452, 470, 590, 600, 480, 455, 330])
    pitch = pitch * (1 + 0.016 * np.sin(2 * math.pi * 5.6 * np.arange(n) / rate) * np.minimum(1.0, t * 4))
    pitch = pitch * (1 + 0.012 * _wander(np, n, rate, 11))
    rough = np.interp(t, [0.0, 0.25, 0.6, 0.8, 1.0], [0.05, 0.18, 0.45, 0.6, 0.5])
    # A shouted "ah": the first two formants high and close together, and a bright top.
    formants = ((930, 190, 1.0), (1420, 210, 0.85), (2850, 300, 0.5), (3700, 380, 0.3))
    voice = _voice(np, rate, pitch, formants, tilt=0.75, rough=rough)
    breath = np.random.default_rng(12).uniform(-1.0, 1.0, n) * 0.035
    loud = np.interp(t, [0.0, 0.03, 0.3, 0.9, 1.0], [0.0, 0.8, 1.0, 0.95, 0.0])
    shimmer = 1 + 0.06 * _wander(np, n, rate, 13, every_ms=9.0)
    return _unit(np, (_unit(np, voice) + breath) * loud * shimmer)


def sonar_samples(rate=tones.RATE):
    """A submarine's sonar: one clear ping, and its echo coming back twice, fainter and duller each time."""
    np = _np()
    n = int(rate * 1.9)
    out = np.zeros(n)
    for at_ms, level, pitch, ring in ((0, 1.0, 1318.5, 5.0), (620, 0.38, 1305.0, 6.0), (1180, 0.15, 1296.0, 7.5)):
        start = int(rate * at_ms / 1000)
        m = n - start
        t = np.arange(m) / rate
        ping = np.sin(2 * math.pi * pitch * t) + 0.22 * np.sin(2 * math.pi * pitch * 2.01 * t) * np.exp(-9 * t)
        out[start:] += ping * np.exp(-ring * t) * np.minimum(1.0, t / 0.004) * level
    return _unit(np, out * _fade(np, n, rate, 2, 60))


def klaxon_samples(rate=tones.RATE):
    """A dive klaxon: two blasts of a harsh horn that winds up, holds and winds down. "Ah-OO-gah"."""
    np = _np()
    parts = []
    for _ in range(2):
        n = int(rate * 0.62)
        t = np.arange(n) / n
        pitch = np.interp(t, [0.0, 0.2, 0.78, 1.0], [215, 372, 372, 250])
        formants = ((520, 420, 1.0), (1500, 900, 0.75), (2600, 1200, 0.4))
        horn = _voice(np, rate, pitch, formants, tilt=0.55, rough=np.full(n, 0.12), harmonics=40)
        buzz = 1 + 0.18 * np.sin(2 * math.pi * 43 * np.arange(n) / rate)      # the rattle of the diaphragm
        parts.append(_unit(np, horn) * buzz * _fade(np, n, rate, 25, 60))
        parts.append(np.zeros(int(rate * 0.11)))
    return _unit(np, np.concatenate(parts[:-1]))


def radar_samples(rate=tones.RATE):
    """A lock-on warning: beeps that come faster and faster, then one solid tone."""
    np = _np()
    parts = []
    for gap_ms in (190, 150, 115, 85, 60, 42, 30):
        n = int(rate * 0.05)
        t = np.arange(n) / rate
        beep = np.where(np.sin(2 * math.pi * 1175 * t) >= 0, 1.0, -1.0) * 0.5 + np.sin(2 * math.pi * 1175 * t) * 0.5
        parts.append(beep * _fade(np, n, rate, 2, 4))
        parts.append(np.zeros(int(rate * gap_ms / 1000)))
    n = int(rate * 0.48)
    t = np.arange(n) / rate
    lock = np.where(np.sin(2 * math.pi * 1568 * t) >= 0, 1.0, -1.0) * 0.5 + np.sin(2 * math.pi * 1568 * t) * 0.5
    parts.append(lock * _fade(np, n, rate, 2, 25))
    return _unit(np, np.concatenate(parts))


def laser_samples(rate=tones.RATE):
    """Three shots of a ray gun: each one a quick slide from very high to low. Pew, pew, pew."""
    np = _np()
    parts = []
    for top, ms in ((3300, 150), (3000, 150), (3600, 230)):
        n = int(rate * ms / 1000)
        t = np.arange(n) / n
        freq = top * (240.0 / top) ** t
        angle = 2 * math.pi * np.cumsum(freq) / rate
        zap = np.sin(angle) * 0.7 + (2 / math.pi) * np.arcsin(np.sin(angle)) * 0.3
        parts.append(zap * (1 - t) ** 0.6 * _fade(np, n, rate, 1, 6))
        parts.append(np.zeros(int(rate * 0.075)))
    return _unit(np, np.concatenate(parts[:-1]))


def owl_samples(rate=tones.RATE):
    """An owl at night: hoo, hoo-hoo, hooo. Soft, round and low, the last call the longest."""
    np = _np()
    parts = []
    for ms, pitch, gap_ms in ((300, 392, 190), (170, 398, 70), (200, 396, 230), (640, 380, 0)):
        n = int(rate * ms / 1000)
        t = np.arange(n) / n
        track = pitch * (1 + 0.035 * np.sin(math.pi * np.minimum(1.0, t * 2.2))) * (1 - 0.05 * t ** 2)
        angle = 2 * math.pi * np.cumsum(track) / rate
        hoot = np.sin(angle) + 0.22 * np.sin(2 * angle) + 0.07 * np.sin(3 * angle)
        air = np.random.default_rng(int(pitch) + ms).uniform(-1.0, 1.0, n) * 0.025
        swell = np.sin(math.pi * np.minimum(1.0, t * 1.25) ** 0.8) ** 0.7 * (1 - 0.35 * t)
        parts.append((hoot + air) * swell * _fade(np, n, rate, 30, 70))
        parts.append(np.zeros(int(rate * gap_ms / 1000)))
    return _unit(np, np.concatenate(parts))


def arcade_samples(rate=tones.RATE):
    """An old arcade machine paying out: a quick run up the notes in square waves, and a last note that wobbles."""
    np = _np()
    parts = []
    notes = (523.25, 659.25, 783.99, 1046.5, 1318.5)
    for i, pitch in enumerate(notes):
        n = int(rate * 0.068)
        t = np.arange(n) / rate
        duty = 0.25 if i % 2 else 0.5
        square = np.where((pitch * t) % 1.0 < duty, 1.0, -1.0)
        parts.append(square * _fade(np, n, rate, 1, 5) * 0.8)
    n = int(rate * 0.42)
    t = np.arange(n) / rate
    track = 1567.98 * (1 + 0.02 * np.sin(2 * math.pi * 13 * t))
    cycles = np.cumsum(track) / rate
    last = np.where(cycles % 1.0 < 0.5, 1.0, -1.0) * np.exp(-3.2 * t)
    parts.append(last * _fade(np, n, rate, 1, 40))
    return _unit(np, np.concatenate(parts))


def _crow_array(rate=tones.RATE):
    return _np().asarray(crow_samples(rate), dtype=float)


# key: (name shown in Settings, version, what makes it). Bump a version when its sound changes: tone_folder() hashes
# the tone list, so an old copy of the sound is never played.
SCREAM = "scream"
SYNTHS = {
    CROW: ("Crow caw", CROW_VERSION, _crow_array),
    SCREAM: ("AAAAAAAA", 1, scream_samples),
    "sonar": ("Sonar", 1, sonar_samples),
    "klaxon": ("Klaxon", 1, klaxon_samples),
    "radar": ("Radar lock", 1, radar_samples),
    "laser": ("Laser", 1, laser_samples),
    "owl": ("Owl", 1, owl_samples),
    "arcade": ("Arcade", 1, arcade_samples),
}
NEW = (SCREAM, "sonar", "klaxon", "radar", "laser", "owl", "arcade")      # shown after the engine's own tones

_engine_render = tones.render
_made = {}


def samples(tone, rate=tones.RATE):
    """One of the sounds above as floats in -1..1, made once and kept."""
    key = (tone, rate)
    found = _made.get(key)
    if found is None:
        found = _made[key] = SYNTHS[tone][2](rate)
    return found


def render(tone, volume="high"):
    """tones.render, with the sounds above added. The other tones are the engine's own."""
    if tone not in SYNTHS:
        return _engine_render(tone, volume)
    np = _np()
    peak = 32767 * tones.VOLUMES.get(volume, tones.VOLUMES["high"])
    return np.clip(samples(tone) * peak, -32767, 32767).astype("<i2")


def register():
    """Add the sounds to the tones on offer. Safe to call more than once."""
    # The segments say nothing to the engine's renderer; render() above makes the sound. They are there so that the
    # tone list hashes to a new folder when a sound changes, and so that a tone has a length to be read.
    lengths = {CROW: 1180, SCREAM: 2500, "sonar": 1900, "klaxon": 1350, "radar": 1600, "laser": 680, "owl": 1800,
               "arcade": 760}
    for key, (label, version, _make) in SYNTHS.items():
        tones.TONES[key] = (label, [(0, 0, lengths[key], key, version, "lin")])
    order = [t for t in tones.ORDER if t not in SYNTHS]
    last = [t for t in order if t == "silent"]
    order = [CROW] + [t for t in order if t != "silent"] + list(NEW) + last
    tones.ORDER = tuple(order)
    tones.render = render
