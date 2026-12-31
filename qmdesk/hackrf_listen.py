"""Radio with a HackRF on Linux, receive only. Adapted from Quartermaster sdr/hackrf_listen.py; GPL-3.0 (see LICENSE).

hackrf_transfer sends 8 MS/s of samples to the bundled receive-demod helper (native/receive_demod.c), which turns one
AM or FM frequency into sound. The rest is listen.Listener's: the player, the volume, the meter and the recording.
The aircraft receiver chosen on the Stick tab is a separate choice; the same HackRF never does both at once.
No Qt here.
"""

from dataclasses import dataclass
import re
import shutil
import subprocess
import threading
import time

from . import WINDOWS, hackrf, hackrf_aircraft, listen, receive_demod

RATE = 8_000_000
OFFSET = 250_000
GAINS = (0, 16, 32, 48, 64, 80)
AUTO_GAIN = 32
MODES = {"am": ("am", 12000), "fm": ("nfm", 16000), "wbfm": ("wfm", 32000)}
LOW_MHZ, PRO_LOW_MHZ, HIGH_MHZ = 1.0, 0.1, 5999.75
CHOICE = "hackrf:"          # the receiver setting: "auto" is an RTL-SDR stick, else this and the HackRF's serial
US_DEEMPHASIS = ("US", "CA", "MX", "KR")

NOT_HERE = "Radio with a HackRF needs Linux. Choose the RTL-SDR stick"
GONE = "The chosen HackRF is not connected. Connect it, or choose the RTL-SDR stick"
NO_TOOL = "hackrf_transfer is missing. Install the hackrf package"
ONE_ONLY = "A HackRF plays one frequency at a time. Choose the RTL-SDR stick to scan"
NO_SSB = "A HackRF plays AM and FM here. Choose the RTL-SDR stick for USB and LSB"


def chosen(settings):
    """The serial of the HackRF Radio is set to, or ""."""
    value = str(settings.get("listen_receiver") or "")
    if not value.startswith(CHOICE):
        return ""
    try:
        return hackrf.serial_number(value[len(CHOICE):])
    except ValueError:
        return ""


def find(serial, devices=None):
    """The connected HackRF with this serial, or None."""
    for device in (hackrf.devices() if devices is None else devices):
        if device.get("serial") == serial:
            return device
    return None


def is_pro(device):
    return bool(re.search(r"\bhackrf pro\b", str((device or {}).get("label", "")), re.I))


def low_mhz(device):
    return PRO_LOW_MHZ if is_pro(device) else LOW_MHZ


def total_gain(gain):
    """The page's gain in the steps a HackRF has; the RF amplifier stays off in every one."""
    if gain in (None, "", "auto"):
        return AUTO_GAIN
    return min(GAINS, key=lambda step: abs(step - float(gain)))


def gains(total):
    if type(total) is not int or total not in GAINS:
        raise ValueError("Choose a gain a HackRF has")
    lna = min(40, (total // 16) * 8)
    return lna, total - lna


@dataclass(frozen=True)
class Request:
    hz: int
    mode: str                   # as the page names it: am, fm or wbfm
    gain: int = AUTO_GAIN
    deemphasis: int = 75
    pro: bool = False


def commands(tools, serial, request, prefix=()):
    serial = hackrf.serial_number(serial)
    low = int((PRO_LOW_MHZ if request.pro else LOW_MHZ) * 1e6)
    if type(request.hz) is not int or not low <= request.hz <= int(HIGH_MHZ * 1e6) or request.mode not in MODES or \
            request.deemphasis not in (50, 75):
        raise ValueError("A HackRF cannot tune to that")
    lna, vga = gains(request.gain)
    receiver = [tools.transfer, "-d", serial, "-r", "-", "-f", str(request.hz + OFFSET), "-s", str(RATE),
                "-b", "1750000", "-a", "0", "-p", "0", "-l", str(lna), "-g", str(vga)]
    decoder = [tools.decoder, "--mode", MODES[request.mode][0], "--deemphasis", str(request.deemphasis)]
    return list(prefix) + receiver, list(prefix) + decoder


def probe(transfer, helper, launcher=subprocess.Popen, cancelled=None):
    """Read both programs' own help before the HackRF is opened."""
    try:
        text = hackrf._capture([transfer, "-h"], launcher, 3.0, cancelled)
        protocol = hackrf._capture([helper, "--protocol"], launcher, 3.0, cancelled).strip()
    except (OSError, subprocess.SubprocessError) as exc:
        raise hackrf.Unavailable("The HackRF programs could not be started (%s)" % type(exc).__name__) from exc
    if "stdout" not in text.lower() or any(
            not re.search(r"(?<!\S)" + re.escape(flag) + r"(?=\s)", text.replace("[", " "))
            for flag in ("-d", "-r", "-f", "-s", "-b", "-a", "-p", "-l", "-g")):
        raise hackrf.Unavailable("hackrf_transfer is too old for Radio. Update the hackrf package")
    if protocol != receive_demod.PROTOCOL:
        raise hackrf.Unavailable("The HackRF sound helper does not match this version. Reinstall the app")
    return hackrf.Tools(transfer, helper)


class Transport(hackrf.Transport):
    decoder_ended = "The HackRF sound helper ended (exit %d)"
    pipe_failed = "The HackRF receiver pipe failed (%s)"

    def __init__(self, tools, serial, request, **kwargs):
        self.request = request
        super().__init__(tools, serial, **kwargs)

    def commands(self, tools, serial, lna, vga, prefix):
        return commands(tools, serial, self.request, prefix)

    @staticmethod
    def convert_iq(block):
        return block            # the helper reads signed samples, as the HackRF sends them


class Listener(listen.Listener):
    """listen.Listener with a HackRF in place of rtl_fm. Its programs are checked and started on a thread, because
    that can take seconds and the page must not wait for it."""

    uses_stick = False
    receiver = "HackRF"

    def __init__(self, serial, freqs, mode="am", gain="auto", volume=70, *, country="", pro=False, helper=None,
                 lock_dir=None, prefix=(), launcher=subprocess.Popen, which=shutil.which):
        super().__init__(0, freqs, mode, 0, gain, volume, launcher=launcher, which=which)
        self.serial, self.pro, self.helper = serial, pro, helper
        self.lock_dir, self.prefix = lock_dir, prefix
        self.deemphasis = 75 if country in US_DEEMPHASIS else 50
        self.rate = MODES.get(mode, ("", self.rate))[1]
        self._opening = threading.Lock()

    def start(self):
        why = ("" if not WINDOWS else NOT_HERE) or (ONE_ONLY if listen.scanning(self.freqs) else "") or \
            (NO_SSB if self.mode not in MODES else "")
        if why:
            self.state, self.error = "failed", why
            return False
        transfer, player = self.which("hackrf_transfer"), listen.find_player(self.which)
        if not transfer or player is None:
            self.state, self.error = "missing", NO_TOOL if not transfer else listen.NO_SPEAKER
            return False
        try:
            helper = self.helper or str(receive_demod.resolve())
            request = Request(int(self.freqs[0]), self.mode, total_gain(self.gain), self.deemphasis, self.pro)
            commands(hackrf.Tools(transfer, helper), self.serial, request)
        except ValueError as exc:
            self.state, self.error = "failed", str(exc)
            return False
        self.state, self.started = "running", time.monotonic()
        thread = threading.Thread(target=self._begin, args=(transfer, helper, request, player), daemon=True,
                                  name="listen-hackrf")
        self._threads.append(thread)
        thread.start()
        return True

    def _begin(self, transfer, helper, request, player):
        try:
            tools = probe(transfer, helper, self.launcher, self._stop.is_set)
            with self._opening:
                if self._stop.is_set():
                    return
                self._radio = Transport(tools, self.serial, request, lock_dir=self.lock_dir, prefix=self.prefix,
                                        launcher=self.launcher)
            speaker = self.launcher(player(self.rate), stdin=subprocess.PIPE, stdout=subprocess.DEVNULL,
                                    stderr=subprocess.DEVNULL)
            with self._opening:
                self._player = speaker
            if self._stop.is_set():
                self._end_processes()
                return
        except (hackrf.Unavailable, OSError, ValueError, subprocess.SubprocessError) as exc:
            self._reject(str(exc) if isinstance(exc, (hackrf.Unavailable, ValueError)) else
                         "Radio could not start: %s" % (getattr(exc, "strerror", None) or type(exc).__name__))
            return
        self._pump()
        self._end_processes()

    def _explain(self):
        radio = self._radio
        if radio is None:
            return ""
        try:
            radio.wait(8)       # its own thread is ending the programs, and then knows why they ended
        except subprocess.TimeoutExpired:
            pass
        return hackrf_aircraft.stopped(radio, find(self.serial) is not None)[1]

    def _end_processes(self):
        with self._opening:
            radio, player = self._radio, self._player
        if radio is not None:
            radio.close()
        if player is not None:
            try:
                player.stdin.close()
            except OSError:
                pass
            try:
                player.terminate()
                player.wait(timeout=listen.STOP_WAIT)
            except (OSError, subprocess.SubprocessError):
                player.kill()
