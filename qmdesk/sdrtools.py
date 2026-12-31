"""One RTL-SDR stick does one thing at a time. This module knows who holds which stick and who lets go for whom,
and starts the tools of the RTL-SDR tab that the Controller only opens the door to: the spectrum scan, the stick's
own check, and what a tool needs before it may take a stick.

The rules, the same for every tool:
- A wardrive keeps its sticks until it ends: its aircraft receiver on the first stick, and the sensors it started.
  Nothing takes those, and the words say why and that a second stick does both.
- A free stick is used first, and the last one of them, so the first stays free for aircraft.
- With no stick free, the tool you start last takes one over and what had it stops, with a line saying so. The
  stick's check gives way first, then Spectrum, Waterfall, Radio, Sensors you started by hand, and last the
  Aircraft tab's own listening.

Receive only, all of it. No Qt here.
"""

from collections import namedtuple
import shutil
import subprocess
import threading

from . import hackrf_aircraft, listen, receiver, sdrcheck, sdrset, spectrum

AIRCRAFT, RADIO, SPECTRUM, SENSORS, CHECK, DRIVE = "Aircraft", "Radio", "Spectrum", "Sensors", "Stick", "Wardrive"
WATERFALL = "Waterfall"
GIVE_WAY = (CHECK, SPECTRUM, WATERFALL, RADIO, SENSORS, AIRCRAFT)      # who lets go first
NO_STICK = "Plug in an RTL-SDR stick first."
SECOND_STICK = "Another RTL-SDR stick lets both run."

# name: which tool; index: the stick, counted from 0; fixed: a wardrive's, never taken; stop: ends it here and now;
# words: what it is doing, to finish "Stick 1: ..."
Holder = namedtuple("Holder", "name index fixed stop words")


def stick_count(ctl):
    try:
        return len(ctl.sensor_dongles())
    except OSError:
        return 0


def wardrive_listens(ctl):
    """Whether a wardrive's aircraft receiver has the first stick, now or in a moment. With Aircraft on Auto, a
    stick plugged in during the drive is the drive's a few seconds later, when its upkeep starts the receiver: no
    tool may take it in between, or the receiver would find it busy and the drive would log no aircraft."""
    if hackrf_aircraft.enabled(getattr(ctl, "prefs", {})):
        return False
    drive = ctl.drive if ctl.wardriving else None
    if drive is None or ctl.demo:
        return False
    if getattr(drive, "aircraft", None) is not None or getattr(drive, "_sky_waiting", False):
        return True
    return getattr(drive, "cfg", {}).get("adsb", "auto") == "auto" and stick_count(ctl) > 0


def viewer_listens(ctl):
    """Whether the Aircraft tab listens with the first stick by itself (it only reads along with a wardrive's)."""
    sky = ctl.sky
    if getattr(sky, "source", "auto") in ("hackrf", "adsbee"):
        return False
    if sky is None or ctl.demo:
        return False
    try:
        st = sky.status()
    except Exception:
        return True
    return not st.get("shared") and st.get("state") in ("running", "system")


def stop_viewer(ctl):
    """The Aircraft tab lets go of the stick, here and now: it is free when this returns."""
    sky, ctl.sky = ctl.sky, None
    ctl.sky_by_drive = None
    if sky is not None:
        try:
            sky.stop()
        except Exception:
            pass


def stop_radio(ctl):
    listener, ctl.listener = ctl.listener, None
    if listener is not None:
        listener.stop()


def holders(ctl, count=None):
    """Who has a stick now. count: how many sticks are plugged in, when the one who asks has counted them.

    A tool is listed on the stick it sits on now, not the number it was started with. Sticks are numbered from
    0 with no gaps, so when one is pulled a tool started on a later one keeps the stick it opened under a lower
    number: with two sticks Radio takes stick 2, and once the other is pulled Radio's is the only one, stick 1."""
    if count is None:
        count = stick_count(ctl)

    def at(index):
        return min(index, count - 1) if count > 0 else index

    found = []
    if wardrive_listens(ctl):
        found.append(Holder(DRIVE, 0, True, None, "the wardrive, logging aircraft"))
    elif viewer_listens(ctl):
        found.append(Holder(AIRCRAFT, 0, False, lambda: stop_viewer(ctl), "Aircraft"))
    if ctl.sensors_running():
        by_drive = bool(ctl.sensor_by_drive) and ctl.wardriving
        found.append(Holder(DRIVE if by_drive else SENSORS, at(ctl.sensor_listener.index), by_drive,
                            ctl.stop_sensors, "the wardrive, listening for sensors" if by_drive else "Sensors"))
    if ctl.listening() and getattr(ctl.listener, "uses_stick", True):
        found.append(Holder(RADIO, at(ctl.listener.index), False, lambda: stop_radio(ctl), "Radio"))
    if ctl.scanning_spectrum():
        found.append(Holder(SPECTRUM, at(ctl.spectrum.index), False, lambda: stop_spectrum(ctl), "Spectrum"))
    if receiving(ctl) and ctl.receiver.source.uses_stick:
        found.append(Holder(WATERFALL, at(ctl.receiver.source.index), False, lambda: stop_receiver(ctl), WATERFALL))
    elif ctl.receiver_ending is not None and ctl.receiver_ending.is_alive():
        found.append(Holder(WATERFALL, at(ctl.receiver_ending.index), False, lambda: _receiver_ended(ctl), WATERFALL))
    job = ctl.stick_job
    if job is not None and job.state == "running":
        found.append(Holder(CHECK, at(job.index), False, job.stop,
                            "measuring its frequency error" if job.measure else "being checked"))
    return found


def note(ctl, words):
    """A line for the user about a stick that changed hands; the window shows it as a toast."""
    ctl.stick_notes = list(ctl.stick_notes) + [words]


def _kept_by_drive(held, count, tool, want=None):
    what = " and ".join(sorted({"aircraft" if "aircraft" in h.words else "sensors" for h in held if h.fixed}))
    if want is not None and count > 1:
        # One stick was asked for by number (the Stick tab's check): the others may well be free.
        return "The wardrive is using stick %d for %s, and keeps it until it ends." % (want + 1, what)
    if count == 1:
        return "The wardrive is using the only RTL-SDR stick for %s, and keeps it until it ends. Plug in a second " \
               "stick to use %s while you drive." % (what, tool)
    return "The wardrive is using every RTL-SDR stick, for %s, and keeps them until it ends. Plug in another stick " \
           "to use %s while you drive." % (what, tool)


def stick_model(ctl, index):
    """Which RTL-SDR Blog stick this is ("v3", "v4", "v4l"), or "" for any other."""
    try:
        sticks = ctl.sensor_dongles()
    except OSError:
        return ""
    return listen.model_of(sticks[index].get("label")) if 0 <= index < len(sticks) else ""


def stick_for(ctl, freqs):
    """The stick Radio must have for these frequencies: (None, "") when any will do, (its number, "") for the one
    that hears below 24 MHz, or (None, why not)."""
    try:
        if not listen.below_hf(freqs):
            return None, ""
    except ValueError as exc:
        return None, str(exc)
    fit = [index for index in range(stick_count(ctl)) if stick_model(ctl, index)]
    if not fit:
        return None, listen.NO_HF if stick_count(ctl) else NO_STICK
    taken = {h.index for h in holders(ctl) if h.name != RADIO}
    return next((index for index in reversed(fit) if index not in taken), fit[-1]), ""


def hackrf_for_aircraft(ctl):
    """Aircraft are about to be heard with a HackRF: Radio lets go of it first."""
    if hackrf_aircraft.source(getattr(ctl, "prefs", {})) != "hackrf" or not ctl.listening() or \
            getattr(ctl.listener, "uses_stick", True):
        return False
    stop_radio(ctl)
    ctl.listen_note = "Radio stopped: aircraft are heard with the HackRF."
    note(ctl, ctl.listen_note)
    return True


def ready(tool, found):
    """What claim() asks before it stops anything for a tool: "" when the tool's program is installed, or the
    words that say how to install it. tool: its module (listen, spectrum, sensors, sdrcheck); found: hooks()."""
    return lambda: tool.lacks(found.get("which") or shutil.which)


def claim(ctl, tool, want=None, ready=None, *, sticks=None):
    """A stick for a tool the user just started: (index, "") or (None, why not). want: only this stick will do.
    When every stick is busy, the one that gives way first is stopped, and a note says which. ready: asked just
    before that, so nothing is stopped for a tool that cannot start; it answers "" or why not."""
    try:
        sticks = list(ctl.sensor_dongles()) if sticks is None else list(sticks)
    except OSError:
        sticks = []
    count = len(sticks)
    if count <= 0:
        return None, NO_STICK
    if want is not None and want >= count:
        return None, "Stick %d is not plugged in." % (want + 1)
    def available(index):
        error = sticks[index].get("selection_error", "")
        if sticks[index].get("ready") is False and not error:
            from quartermaster.winsdr import problem_words
            error = problem_words(sticks[index])
        return error
    held = [h for h in holders(ctl, count) if h.name != tool]
    if want is not None:
        held = [h for h in held if h.index == want]
    used = {h.index for h in held}
    free = [i for i in range(count) if i not in used and want in (None, i)]
    if free:
        usable = [index for index in free if not available(index)]
        return (usable[-1], "") if usable else (None, available(free[-1]))
    movable = sorted((h for h in held if not h.fixed), key=lambda h: (GIVE_WAY.index(h.name), -h.index))
    if not movable:
        return None, _kept_by_drive(held, count, tool, want)
    loser = movable[0]
    why = available(loser.index)
    if why:
        return None, why
    why = ready() if ready is not None else ""
    if why:
        return None, why
    loser.stop()
    if any(h.name == loser.name and h.index == loser.index for h in holders(ctl, count)):
        return None, "%s is still stopping. Wait before using that RTL-SDR stick." % loser.name
    if tool == CHECK:
        note(ctl, "%s stopped while the stick is checked." % loser.name)
    elif loser.name == CHECK:
        note(ctl, "The stick's check stopped: %s has the stick now." % tool)
    else:
        note(ctl, "%s stopped: %s has the stick now. %s" % (loser.name, tool, SECOND_STICK))
    return loser.index, ""


def in_the_way(ctl, index):
    """For a tool that does not take sticks from others (sensors a wardrive starts): what has this stick, in words,
    or ""."""
    for h in holders(ctl):
        if h.index == index and h.name == RADIO:
            return "Radio is using that RTL-SDR stick. Stop Radio first, or plug in another stick."
        if h.index == index and h.name in (SPECTRUM, WATERFALL, CHECK):
            return "%s is using that RTL-SDR stick. Stop it first, or plug in another stick." % (
                "The stick's check" if h.name == CHECK else h.name)
    return ""


def first_stick_free(ctl):
    """Whether the Aircraft tab may start listening by itself: a stick is plugged in and nothing has the first."""
    if ctl.demo:
        return True             # the demo's sky is made up: it needs no stick
    if hackrf_aircraft.enabled(getattr(ctl, "prefs", {})):
        return hackrf_aircraft.available(ctl.prefs) and not (
            hackrf_aircraft.source(ctl.prefs) == "hackrf" and ctl.listening() and
            not getattr(ctl.listener, "uses_stick", True))
    return stick_count(ctl) > 0 and not any(h.index == 0 for h in holders(ctl) if h.name != AIRCRAFT)


def free_for_aircraft(ctl):
    """Before the Aircraft tab's Listen: "" when it may go ahead, or why not. Aircraft are only ever heard with
    the first stick, so what has that one stops for it. Along with a wardrive it needs no stick of its own."""
    if hackrf_aircraft.enabled(getattr(ctl, "prefs", {})):
        hackrf_for_aircraft(ctl)
        return ""
    if ctl.demo or ctl.wardriving or stick_count(ctl) <= 0:
        return ""
    _index, why = claim(ctl, AIRCRAFT, want=0)
    return why


DRIVE_TAKES = "the wardrive logs aircraft with this stick"


def clear_first_stick(ctl):
    """A wardrive is about to log aircraft with the first stick, or logs them and has lost it: Radio, a spectrum
    scan, a stick check and sensors started by hand let go of it, here and now. (The Aircraft tab's own listening
    is ended by the Controller: it comes back on the drive's receiver.) Returns whether anything stopped."""
    if hackrf_aircraft.enabled(getattr(ctl, "prefs", {})):
        return hackrf_for_aircraft(ctl)
    stopped = False
    for h in holders(ctl):
        if h.index != 0 or h.fixed or h.name not in (RADIO, SPECTRUM, WATERFALL, CHECK, SENSORS):
            continue
        h.stop()
        stopped = True
        name = "The stick's check" if h.name == CHECK else h.name
        note(ctl, "%s stopped: %s. %s" % (name, DRIVE_TAKES, SECOND_STICK))
        words = "topped: %s. Plug in a second stick to do both." % DRIVE_TAKES
        if h.name == SPECTRUM:
            ctl.spectrum_note = "S" + words
        elif h.name == WATERFALL:
            ctl.receiver_note = "S" + words
        elif h.name == RADIO:
            ctl.listen_note = "Radio s" + words
    return stopped


# What the sticks are doing, in words

def uses(ctl):
    """{stick number from 0: what it is doing}."""
    return {h.index: h.words for h in holders(ctl)}


def _one(words):
    """What the only stick is doing, to follow "1 RTL-SDR stick"."""
    if words in (AIRCRAFT, RADIO, SPECTRUM, WATERFALL, SENSORS):
        return "%s is using it" % words
    return "in use by " + words if words.startswith("the wardrive") else words


def summary(ctl):
    """One line for the top of the RTL-SDR page: how many sticks there are and what each is doing."""
    count = stick_count(ctl)
    if count <= 0:
        return "No RTL-SDR stick plugged in"
    busy = sorted((h.index, h.words) for h in holders(ctl, count))
    parts = ["1 RTL-SDR stick" if count == 1 else "%d RTL-SDR sticks" % count]
    if ctl.demo and ctl.sky is not None:
        parts.append("Aircraft: the demo's own sky")
    if count == 1:
        parts += [_one(words) for _index, words in busy]
    else:
        parts += ["stick %d: %s" % (index + 1, words) for index, words in busy]
    if len(parts) == 1:
        parts.append("free" if count == 1 else "all free")
    return "  ·  ".join(parts)


# The tools' own settings, as the tool's command line takes them

def hooks(ctl, launcher=None, which=None, demo_launcher=None, *, sticks=None):
    """How a tool starts its program and finds it: the demo's stand-ins, with a test's own in place of either, or
    nothing at all for the real ones."""
    found = {}
    from . import WINDOWS
    if WINDOWS and not ctl.demo and launcher is None:
        from . import winrtl
        found["launcher"] = winrtl.launcher(ctl.sensor_dongles() if sticks is None else sticks)
    if ctl.demo and demo_launcher is not None:
        found = {"launcher": demo_launcher, "which": lambda name: name}
    if launcher is not None:
        found["launcher"] = launcher
    if which is not None:
        found["which"] = which
    return found


def bias_on(ctl, program, which=None, runner=None):
    """Whether this program is to switch the bias tee on: the setting is on, and its own help lists the option."""
    if not sdrset.current["bias_tee"]:
        return False
    return bool(bias_tools(ctl, which, runner).get(program))


def bias_tools(ctl, which=None, runner=None):
    """{program: it can switch a bias tee on}, from each program's own help."""
    if which is None:
        which = (lambda name: name) if ctl.demo else shutil.which
    if runner is None:
        runner = sdrcheck.demo_runner if ctl.demo else subprocess.run
    return sdrcheck.bias_tee_tools(which, runner)


# Spectrum

def start_spectrum(ctl, lo_hz, hi_hz, gain="auto", band=spectrum.CUSTOM, launcher=None, which=None):
    """Scan from lo_hz to hi_hz. Returns "" when it started, or words saying why not."""
    old = ctl.spectrum
    if old is not None and old.state == "running":
        old.stop()              # here and now: the stick must be free before rtl_power opens it again
    sdrset.load(ctl.prefs)
    found = hooks(ctl, launcher, which, spectrum.demo_launcher())
    index, why = claim(ctl, SPECTRUM, ready=ready(spectrum, found))
    if index is None:
        ctl.spectrum_note = why
        return why
    scan = spectrum.Scan(index, lo_hz, hi_hz, sdrset.gain_value(gain), sdrset.ppm(),
                         bias_on(ctl, spectrum.BINARY, found.get("which")), band, **found)
    if not scan.start():
        ctl.spectrum_note = scan.error
        return scan.error
    scan.port = stick_port(ctl, index)
    ctl.spectrum, ctl.spectrum_note = scan, ""
    return ""


def stick_port(ctl, index):
    """The USB port a stick is on, or None when that cannot be told (the demo has no ports)."""
    if ctl.demo:
        return None
    try:
        sticks = ctl.sensor_dongles()
    except OSError:
        return None
    return sticks[index].get("port") if 0 <= index < len(sticks) else None


def watch(ctl):
    """Looked at about once a second: what a pulled stick leaves behind. Returns whether anything was ended.

    rtl_power does not end when its stick is pulled: it goes on printing the last thing it measured, so the scan
    would say "Scanning" over a still picture and keep the stick's place. A scan whose stick has gone from its
    USB port is ended here, with a line that says why.

    And with two sticks, a wardrive on the first and a tool of yours on the second: when one is pulled and the
    tool is left on the only stick, it lets go, as it would have had the drive started with one stick."""
    ended = _scan_unplugged(ctl)
    ended = _receiver_unplugged(ctl) or ended
    if ctl.wardriving and not ctl.demo and _by_hand(ctl) and stick_count(ctl) == 1 and wardrive_listens(ctl):
        ended = clear_first_stick(ctl) or ended
    return ended


def _by_hand(ctl):
    """Whether a tool the user started has a stick (the Aircraft tab aside, which a wardrive carries along)."""
    job = ctl.stick_job
    radio = ctl.listening() and getattr(ctl.listener, "uses_stick", True)
    live = receiving(ctl) and ctl.receiver.source.uses_stick
    return radio or live or ctl.scanning_spectrum() or job is not None and job.state == "running" or \
        ctl.sensors_running() and not ctl.sensor_by_drive


def _scan_unplugged(ctl):
    scan = ctl.spectrum
    if scan is None or scan.state != "running" or getattr(scan, "port", None) is None:
        return False
    try:
        ports = {stick.get("port") for stick in ctl.sensor_dongles()}
    except OSError:
        return False
    if scan.port in ports:
        return False
    scan.fail(spectrum.UNPLUGGED)
    note(ctl, "Spectrum stopped: its RTL-SDR stick was unplugged.")
    return True


def _receiver_unplugged(ctl):
    live = ctl.receiver
    if not receiving(ctl) or getattr(live, "port", None) is None:
        return False
    try:
        ports = {stick.get("port") for stick in ctl.sensor_dongles()}
    except OSError:
        return False
    if live.port in ports:
        return False
    live.fail(spectrum.UNPLUGGED)
    note(ctl, "Waterfall stopped: its RTL-SDR stick was unplugged.")
    return True


# The live receiver of the Waterfall tab

def receiving(ctl):
    return ctl.receiver is not None and ctl.receiver.state in ("starting", "running")


def start_receiver(ctl, center, rate, gain="auto", address="", recording="", launcher=None, which=None, **settings):
    """Start the Waterfall tab's receiver: a stick here, one behind an rtl_tcp server at `address`, or an IQ
    `recording`. settings: as receiver.Receiver takes them. Returns "" when it started, or words saying why not."""
    stop_receiver(ctl)          # here and now: the stick must be free before rtl_tcp opens it again
    sdrset.load(ctl.prefs)
    ctl.receiver_note = ""
    notes = len(ctl.stick_notes)
    found = hooks(ctl, launcher, which)
    sound = {"which": which} if which is not None else {}
    port = None
    try:
        if recording:
            source = receiver.Recording(recording)
        elif address:
            host, number = receiver.host_port(address)
            source = receiver.Net(host, number, center, rate, gain, sdrset.ppm())
        elif ctl.demo and launcher is None:
            if stick_count(ctl) <= 0:
                raise ValueError(NO_STICK)
            index, why = claim(ctl, WATERFALL)
            if index is None:
                raise ValueError(why)
            from . import sdrdemo
            source, sound = sdrdemo.Source(center, rate), {"sound": False}
            source.index = index
        else:
            want = None
            if center < receiver.LOW_HZ:
                want, why = stick_for(ctl, [str(int(center))])
                if why:
                    raise ValueError(why)
            index, why = claim(ctl, WATERFALL, want=want, ready=ready(receiver, found))
            if index is None:
                raise ValueError(why)
            why = receiver.lacks(found.get("which") or shutil.which)
            if why:
                raise ValueError(why)
            source = receiver.Stick(index, center, rate, gain, sdrset.ppm(),
                                    bias_on(ctl, receiver.BINARY, found.get("which")), stick_model(ctl, index), **found)
            port = stick_port(ctl, index)
    except ValueError as exc:
        ctl.receiver_note = str(exc)
        return ctl.receiver_note
    live = receiver.Receiver(source, **sound, **settings)
    live.port = port
    live.start()
    ctl.receiver = live
    ctl.receiver_note = ctl.stick_notes[-1] if len(ctl.stick_notes) > notes else ""
    return ""


def _receiver_ended(ctl):
    """Wait for a receiver that is still letting go of its stick."""
    ending, ctl.receiver_ending = ctl.receiver_ending, None
    if ending is not None:
        ending.join(timeout=5.0)


def stop_receiver(ctl, wait=True):
    """End the live receiver. wait=False: on a thread, since rtl_tcp takes up to a second to let go of the stick."""
    live = ctl.receiver
    if not receiving(ctl):
        if wait:
            _receiver_ended(ctl)
        return False
    if wait:
        live.stop()
        return True
    live.state = "stopped"
    ending = threading.Thread(target=live.stop, daemon=True, name="receiver-stop")
    if live.source.uses_stick:
        ending.index = live.source.index
        ctl.receiver_ending = ending
    ending.start()
    return True


def stop_spectrum(ctl):
    """End the scan. What it measured stays, to look at and to save."""
    scan = ctl.spectrum
    if scan is not None and scan.state == "running":
        scan.stop()
        return True
    return False


# The stick's own check

def start_job(ctl, index=0, measure=False, launcher=None, which=None, seconds=None):
    """Check a stick, or measure its frequency error. Returns "" when it started, or words saying why not."""
    old = ctl.stick_job
    if old is not None and old.state == "running":
        old.stop()
        if old.state == "running":
            return "The previous RTL-SDR check is still stopping. Try again shortly."
    try:
        sticks = [dict(row) for row in ctl.sensor_dongles()]
    except OSError:
        return NO_STICK
    found = hooks(ctl, launcher, which, sdrcheck.demo_launcher(), sticks=sticks)
    index, why = claim(ctl, CHECK, want=index, ready=ready(sdrcheck, found), sticks=sticks)
    if index is None:
        return why
    # Metadata, reservation and the Windows serial selector use one snapshot.
    # Re-enumeration at launch must not silently check a replacement receiver.
    def identity(rows):
        return tuple(tuple(row.get(key) for key in ("port", "serial", "usb_id", "driver", "problem")) for row in rows)
    expected = identity(sticks)
    start = found.get("launcher", subprocess.Popen)
    def launch(args, **kwargs):
        if identity(ctl.sensor_dongles()) != expected:
            raise OSError("The RTL-SDR connections changed. Select the receiver again.")
        return start(args, **kwargs)
    found["launcher"] = launch
    job = sdrcheck.Job(index, measure, seconds=seconds, device=sticks[index], **found)
    ctl.stick_job = job
    if not job.start():
        return job.error
    return ""


def stop_job(ctl):
    job = ctl.stick_job
    if job is not None and job.state == "running":
        job.stop()
        return True
    return False


def close(ctl):
    """The app is closing: nothing keeps a stick."""
    stop_spectrum(ctl)
    stop_receiver(ctl)
    stop_job(ctl)
