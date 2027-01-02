"""Alert sounds the engine's tone list cannot make from plain sweeps.

Every sound here but one is synthesized, sample by sample. The exception is rangers, a short recording in assets/:

- crow: a crow's caw for a Flock camera. A harsh, buzzy pulse train at a crow's pitch, with the rough period-doubling
  that makes a caw sound hoarse, shaped by the formants of a crow's open beak. Three calls, the last one longest.
- scream: one long "AAAAAAAA", a shouted "ah" held for two and a half seconds, with a voice crack.
- sonar, klaxon, radar, laser, owl, arcade: see each function.
- quest, hop, robo: three short 8-bit jingles, written for this app in the style of an old games console's sound chip
  (pulse, triangle and noise voices). Original tunes: none of them copies a melody or effect from any game.
- hiscore, warp: two louder ones in the style of an 80s arcade cabinet, written for this app the same way.
- oolala: a sung, teasing "Ooh la la", ADULT DEVICE's own sound.
- rangers: six quick communicator beeps, read from assets/rangers.wav.

register() adds them to the engine's tones, so any of them can be picked for any alert kind. No Qt here.
"""

import math
from pathlib import Path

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


# The 8-bit voices: what an old games console's sound chip could play. Two pulse waves with a duty cycle, a triangle
# with its 16 coarse steps, and noise from a 15-bit shift register.

def _pulse(np, freq, rate, duty=0.5):
    """A pulse wave following freq (Hz, one value per sample) with the given duty cycle. Shifted so it averages zero,
    as a speaker hears it: a thin pulse would otherwise push the cone one way for the whole note."""
    cycles = np.cumsum(np.asarray(freq, dtype=float)) / rate
    return np.where(cycles % 1.0 < duty, 1.0 - duty, -duty) / max(duty, 1.0 - duty)


def _triangle(np, freq, rate):
    """The stepped triangle of the old chips: 16 levels up and 16 down, which gives it its soft buzz."""
    cycles = np.cumsum(np.asarray(freq, dtype=float)) / rate
    tri = 1.0 - 4.0 * np.abs((cycles % 1.0) - 0.5)
    return np.round(tri * 7.5) / 7.5


def _chip_noise(np, n, rate, clock_hz, seed=1):
    """Noise as the chips made it: a 15-bit shift register clocked at clock_hz, so a lower clock sounds rougher."""
    reg, out, held, step = 1 + seed, np.empty(n), 1.0, rate / max(1.0, clock_hz)
    acc = 0.0
    for i in range(n):
        acc += 1.0
        if acc >= step:
            acc -= step
            bit = (reg ^ (reg >> 1)) & 1
            reg = (reg >> 1) | (bit << 14)
            held = 1.0 if reg & 1 else -1.0
        out[i] = held
    return out


def _note(np, rate, freq, ms, duty=0.5, decay=0.0, vibrato=0.0):
    """One pulse note: freq Hz for ms, a falling volume if decay (per second), a wobble of vibrato (a fraction)."""
    n = int(rate * ms / 1000)
    t = np.arange(n) / rate
    track = np.full(n, float(freq)) * (1 + vibrato * np.sin(2 * math.pi * 6.5 * t) * np.minimum(1.0, t / 0.08))
    return _pulse(np, track, rate, duty) * np.exp(-decay * t) * _fade(np, n, rate, 1.5, 6)


def _mix_at(np, out, sound, at, level=1.0):
    """Add sound into out starting at sample at, cutting whatever runs past the end."""
    end = min(len(out), at + len(sound))
    if end > at:
        out[at:end] += sound[:end - at] * level


def quest_samples(rate=tones.RATE):
    """Quest chime: the "you found something hidden" moment of an old adventure game. Pulse notes climb in fourths
    (D, G, C, F, B flat) with the second pulse voice playing each one again a beat later as an echo, a triangle holds
    the root underneath, and a bright high D rings out at the end with a slow shimmer. Written for this app."""
    np = _np()
    n = int(rate * 1.45)
    out = np.zeros(n)
    step = 0.085
    climb = (587.33, 783.99, 1046.50, 1396.91, 1864.66)          # D5 G5 C6 F6 B flat 6
    for i, f in enumerate(climb):
        note = _note(np, rate, f, 80, duty=0.25 if i % 2 else 0.125, decay=6.0)
        _mix_at(np, out, note, int(rate * step * i), 0.55)
        _mix_at(np, out, note, int(rate * (step * i + step * 0.5)), 0.22)          # the echo voice
    at = int(rate * step * len(climb))
    ring = _note(np, rate, 2349.32, 1450 - step * len(climb) * 1000 - 10, duty=0.5, decay=2.4, vibrato=0.006)
    _mix_at(np, out, ring, at, 0.5)
    _mix_at(np, out, _note(np, rate, 1174.66, len(ring) * 1000 / rate, duty=0.25, decay=2.8), at, 0.3)
    bass_n = int(rate * 1.4)
    bass = _triangle(np, np.full(bass_n, 146.83), rate) * _fade(np, bass_n, rate, 4, 200)
    _mix_at(np, out, bass * np.exp(-1.2 * np.arange(bass_n) / rate), 0, 0.2)
    return _unit(np, out * _fade(np, n, rate, 1, 40))


def hop_samples(rate=tones.RATE):
    """Pixel hop: an old platform game's hero jumping onto something good. A thin pulse slides up (the jump), lands
    with a little thump of noise, then bounces up a bright E major arpeggio to a held note that wobbles happily.
    Written for this app."""
    np = _np()
    n = int(rate * 1.05)
    out = np.zeros(n)
    jump_n = int(rate * 0.13)
    t = np.arange(jump_n) / jump_n
    jump = _pulse(np, 330.0 * (4.0 ** (t ** 0.7)), rate, 0.125) * _fade(np, jump_n, rate, 1, 10)
    _mix_at(np, out, jump, 0, 0.5)
    land_n = int(rate * 0.06)
    land = _chip_noise(np, land_n, rate, 4000, seed=3) * np.exp(-60 * np.arange(land_n) / rate)
    _mix_at(np, out, land, jump_n, 0.45)
    at = jump_n + int(rate * 0.035)
    for f in (659.25, 830.61, 987.77):                         # E5 G sharp 5 B5, quick and bouncy
        _mix_at(np, out, _note(np, rate, f, 62, duty=0.5, decay=4.0), at, 0.5)
        _mix_at(np, out, _note(np, rate, f * 2, 62, duty=0.25, decay=8.0), at, 0.18)
        at += int(rate * 0.068)
    top_ms = (n - at) / rate * 1000 - 5
    _mix_at(np, out, _note(np, rate, 1318.51, top_ms, duty=0.25, decay=3.0, vibrato=0.018), at, 0.55)
    _mix_at(np, out, _triangle(np, np.full(int(rate * top_ms / 1000), 329.63), rate)
            * _fade(np, int(rate * top_ms / 1000), rate, 3, 120), at, 0.25)
    return _unit(np, out * _fade(np, n, rate, 1, 30))


def robo_samples(rate=tones.RATE):
    """Robo charge: a robot hero powering up in an old action game. A fast three-note pulse arpeggio whirls higher
    and higher as it charges, holds at the top for a moment, then fires: a burst of rough noise over a falling square
    wave. Two quick high blips say it is ready again. Written for this app."""
    np = _np()
    n = int(rate * 1.25)
    out = np.zeros(n)
    charge_n = int(rate * 0.62)
    t = np.arange(charge_n) / rate
    base = 220.0 * (4.0 ** (np.minimum(1.0, t / 0.55)))              # A3 climbing two octaves
    cycle = np.array([1.0, 1.26, 1.5])[(np.arange(charge_n) // int(rate * 0.024)) % 3]
    whirl = _pulse(np, base * cycle, rate, 0.25) * (0.35 + 0.65 * np.minimum(1.0, t / 0.5))
    _mix_at(np, out, whirl * _fade(np, charge_n, rate, 2, 8), 0, 0.5)
    at = charge_n + int(rate * 0.02)
    blast_n = int(rate * 0.3)
    bt = np.arange(blast_n) / rate
    burst = _chip_noise(np, blast_n, rate, 9000, seed=7) * np.exp(-12 * bt)
    drop = _pulse(np, 880.0 * (0.12 ** (bt / 0.3)), rate, 0.5) * np.exp(-6 * bt)
    _mix_at(np, out, (burst * 0.55 + drop * 0.6) * _fade(np, blast_n, rate, 1, 20), at, 1.0)
    at += blast_n + int(rate * 0.09)
    for f in (1760.0, 2637.02):                                   # A6, E7
        _mix_at(np, out, _note(np, rate, f, 55, duty=0.5, decay=5.0), at, 0.45)
        at += int(rate * 0.085)
    return _unit(np, out * _fade(np, n, rate, 1, 30))


def _loud(np, samples, drive=2.2):
    """Pushed hard into a soft limit, as an arcade cabinet's little amplifier did: the quiet parts come up so the
    whole sound is loud, and the peaks round off instead of clipping flat."""
    return np.tanh(_unit(np, samples) * drive) / math.tanh(drive)


def hiscore_samples(rate=tones.RATE):
    """High score: an 80s arcade cabinet flashing NEW HIGH SCORE. A square-wave run races up two octaves of C major,
    hammers the top note three times over a noise snare, and lands on a held, wobbling major chord while a triangle
    bass bounces in octaves underneath. Loud on purpose. Written for this app."""
    np = _np()
    n = int(rate * 1.5)
    out = np.zeros(n)
    run = (523.25, 659.25, 783.99, 1046.50, 1318.51, 1567.98, 2093.00)       # C5 E5 G5 C6 E6 G6 C7
    at, step = 0, int(rate * 0.052)
    for f in run:
        _mix_at(np, out, _note(np, rate, f, 50, duty=0.5, decay=2.0), at, 0.6)
        _mix_at(np, out, _note(np, rate, f / 2, 50, duty=0.25, decay=2.0), at, 0.3)
        at += step
    for i in range(3):                                                    # da-da-da on the top note
        _mix_at(np, out, _note(np, rate, 1760.0 if i < 2 else 1975.53, 70, duty=0.5, decay=1.5), at, 0.6)
        snare_n = int(rate * 0.05)
        snare = _chip_noise(np, snare_n, rate, 11000, seed=5 + i) * np.exp(-45 * np.arange(snare_n) / rate)
        _mix_at(np, out, snare, at, 0.35)
        at += int(rate * 0.09)
    hold_ms = (n - at) / rate * 1000 - 5
    for f, level, duty in ((2093.00, 0.55, 0.5), (1567.98, 0.35, 0.25), (1318.51, 0.3, 0.125)):   # C major, held
        _mix_at(np, out, _note(np, rate, f, hold_ms, duty=duty, decay=0.9, vibrato=0.012), at, level)
    bass_t = np.arange(n) / rate
    bass_f = np.where((bass_t // 0.104) % 2 == 0, 130.81, 261.63)            # C3, C4, C3, C4...
    _mix_at(np, out, _triangle(np, bass_f, rate) * _fade(np, n, rate, 3, 250), 0, 0.35)
    return _unit(np, _loud(np, out, 3.0) * _fade(np, n, rate, 1, 60))


def warp_samples(rate=tones.RATE):
    """Warp alarm: the "enemy fleet incoming" warning of an 80s space shooter. Four hard square-wave whoops dive from
    high to low, each answered by a quick rising blip, over a throbbing low pulse and a burst of rough noise at the
    start of each whoop. Loud on purpose. Written for this app."""
    np = _np()
    n = int(rate * 1.6)
    out = np.zeros(n)
    whoop_n, every = int(rate * 0.27), int(rate * 0.38)
    t = np.arange(whoop_n) / whoop_n
    for i in range(4):
        at = i * every
        dive = _pulse(np, 1900.0 * (0.16 ** t), rate, 0.5) * _fade(np, whoop_n, rate, 2, 25)
        _mix_at(np, out, dive, at, 0.65)
        burst_n = int(rate * 0.04)
        burst = _chip_noise(np, burst_n, rate, 7000, seed=9 + i) * np.exp(-70 * np.arange(burst_n) / rate)
        _mix_at(np, out, burst, at, 0.3)
        blip_n = int(rate * 0.07)
        bt = np.arange(blip_n) / blip_n
        blip = _pulse(np, 880.0 * (2.0 ** bt), rate, 0.25) * _fade(np, blip_n, rate, 1, 10)
        _mix_at(np, out, blip, at + whoop_n + int(rate * 0.015), 0.45)
    throb_t = np.arange(n) / rate
    throb = _pulse(np, np.full(n, 98.0), rate, 0.5) * (0.6 + 0.4 * np.sin(2 * math.pi * 7.9 * throb_t))
    _mix_at(np, out, throb * _fade(np, n, rate, 5, 200), 0, 0.22)
    return _unit(np, _loud(np, out, 2.6) * _fade(np, n, rate, 1, 60))


def _sung(np, rate, f0, formants, tilt=0.9, harmonics=36):
    """A sung vowel whose formants move: like _voice, but each formant centre (and width) may be one value per
    sample, so a vowel can glide into another (the l of "la" opening into the a)."""
    phase = 2 * math.pi * np.cumsum(f0) / rate
    out = np.zeros(len(f0))
    for k in range(1, harmonics + 1):
        freq = f0 * k
        if float(freq.min()) > rate * 0.45:
            break
        gain = np.zeros(len(f0))
        for centre, width, level in formants:
            gain += level / (1.0 + ((freq - centre) / (width / 2.0)) ** 2)
        gain = np.where(freq < rate * 0.45, gain, 0.0)
        out += np.sin(k * phase) * gain / k ** tilt
    return out


def oolala_samples(rate=tones.RATE):
    """Ooh la la: a teasing, sung "Ooooh" that swoops up and settles, then "la" and a higher, held "LAAA" with a
    playful wobble that tips down at the end. A synthesized singing voice (vowel formants over a pitch track): nothing
    recorded. Written for this app as ADULT DEVICE's sound."""
    np = _np()
    n = int(rate * 1.75)
    t = np.arange(n) / rate
    # Where each syllable starts and ends, in seconds.
    oo, la1, la2 = (0.0, 0.72), (0.80, 1.02), (1.08, 1.75)
    pitch = np.interp(t, [0.0, 0.16, 0.42, 0.66, 0.72, 0.80, 1.02, 1.08, 1.5, 1.75],
                      [300, 330, 500, 400, 405, 523.25, 523.25, 659.25, 659.25, 560])
    sway = np.where(t > 1.15, 0.03 * np.sin(2 * math.pi * 6.2 * t) * np.minimum(1.0, (t - 1.15) / 0.2), 0.0)
    pitch = pitch * (1 + sway + 0.006 * _wander(np, n, rate, 21))

    def glide(points):
        return np.interp(t, [p for p, _ in points], [v for _, v in points])

    # "oo" (F1 low, F2 low), then an l before each a (F2 up, F1 low), opening into "ah".
    f1 = glide([(0.0, 320), (0.72, 330), (0.80, 360), (0.85, 760), (1.02, 760), (1.08, 360), (1.14, 780),
                (1.75, 780)])
    f2 = glide([(0.0, 760), (0.72, 800), (0.80, 1350), (0.85, 1220), (1.02, 1220), (1.08, 1350), (1.14, 1230),
                (1.75, 1230)])
    f3 = glide([(0.0, 2500), (0.80, 2700), (0.85, 2600), (1.08, 2700), (1.14, 2600), (1.75, 2600)])
    voice = _sung(np, rate, pitch, ((f1, 130, 1.0), (f2, 170, 0.6), (f3, 260, 0.28), (3500, 400, 0.12)))
    # Each vowel resonates differently with the pitch (the "oo" booms where its pitch meets its low formant), so the
    # voice is evened out first and then given the loudness each syllable is sung with.
    win = max(1, int(rate * 0.03))
    power = np.convolve(voice ** 2, np.ones(win) / win, "same")
    voice = voice / np.sqrt(np.maximum(power, float(np.max(power)) * 1e-3))
    loud = np.zeros(n)
    for (start, end), level in zip((oo, la1, la2), (0.85, 0.8, 1.0)):
        a, b = int(rate * start), min(n, int(rate * end))
        loud[a:b] = _fade(np, b - a, rate, 35 if start == 0 else 18, 70) * level
    # The l: a short dip as the tongue touches, before each "a" opens.
    for start in (la1[0], la2[0]):
        loud *= 1 - 0.55 * np.exp(-(((t - start - 0.015) / 0.02) ** 2))
    breath = np.random.default_rng(22).uniform(-1.0, 1.0, n) * 0.02
    return _unit(np, (_unit(np, voice) * 0.9 + breath) * loud)


def rangers_samples(rate=tones.RATE):
    """Six communicator beeps: the recording in assets/, at the rate asked for."""
    np = _np()
    sound = tones.read_wav(RANGERS_FILE)
    if rate != tones.RATE:
        count = int(len(sound) * rate / tones.RATE)
        sound = np.interp(np.arange(count) * tones.RATE / rate, np.arange(len(sound)), sound)
    return sound


def _crow_array(rate=tones.RATE):
    return _np().asarray(crow_samples(rate), dtype=float)


# key: (name shown in Settings, version, what makes it). Bump a version when its sound changes: tone_folder() hashes
# the tone list, so an old copy of the sound is never played.
SCREAM = "scream"
OOLALA = "oolala"
RANGERS = "rangers"
RANGERS_FILE = Path(__file__).resolve().parent / "assets" / "rangers.wav"
SYNTHS = {
    CROW: ("Crow caw", CROW_VERSION, _crow_array),
    SCREAM: ("AAAAAAAA", 1, scream_samples),
    "sonar": ("Sonar", 1, sonar_samples),
    "klaxon": ("Klaxon", 1, klaxon_samples),
    "radar": ("Radar lock", 1, radar_samples),
    "laser": ("Laser", 1, laser_samples),
    "owl": ("Owl", 1, owl_samples),
    "arcade": ("Arcade", 1, arcade_samples),
    "quest": ("Quest chime", 1, quest_samples),
    "hop": ("Pixel hop", 1, hop_samples),
    "robo": ("Robo charge", 1, robo_samples),
    "hiscore": ("High score", 1, hiscore_samples),
    "warp": ("Warp alarm", 1, warp_samples),
    OOLALA: ("Oo la la", 1, oolala_samples),
    RANGERS: ("Rangers", 1, rangers_samples),
}
NEW = (SCREAM, "sonar", "klaxon", "radar", "laser", "owl", "arcade", "quest", "hop", "robo", "hiscore", "warp",
       OOLALA, RANGERS)      # shown after the engine's own tones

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
               "arcade": 760, "quest": 1450, "hop": 1050, "robo": 1250, "hiscore": 1500, "warp": 1600,
               OOLALA: 1750, RANGERS: 1550}
    for key, (label, version, _make) in SYNTHS.items():
        tones.TONES[key] = (label, [(0, 0, lengths[key], key, version, "lin")])
    order = [t for t in tones.ORDER if t not in SYNTHS]
    last = [t for t in order if t == "silent"]
    order = [CROW] + [t for t in order if t != "silent"] + list(NEW) + last
    tones.ORDER = tuple(order)
    tones.render = render
