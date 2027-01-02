"""6 GHz node modes: this computer as the 6 GHz node of another wardriver, which logs what it hears.

Two modes, the same two as Quartermaster's own, over the same radio helper: a Biscuit node (it reports to a Biscuit as
a Pager) and a JCMK node (an external 6 GHz node of justcallmekoko's ESP32 Dual Band Wardriver). One runs at a time,
and never beside a wardrive or Recon. The words follow Quartermaster's ui/biscuit_screen.py and ui/jcmk_screen.py.
"""

import threading

from quartermaster import biscuit, faults, jcmk, radio_helper

from . import WINDOWS

BISCUIT, JCMK = "biscuit", "jcmk"
NAMES = {BISCUIT: "Biscuit", JCMK: "JCMK"}
LINUX_ONLY = "6 GHz node modes run on Linux. Windows does not let an app listen and send on an adapter this way."
HOLD_EVERY = 5.0        # seconds between looks at the Wi-Fi country while a node runs

# state: (word, what to do, tone). The tones are those of hwpages.TONE.
_SHARED = {
    biscuit.STARTING: ("Starting", "Putting the 6 GHz adapter in node mode.", "warn"),
    biscuit.STOPPING: ("Stopping", "Putting the adapter back.", "warn"),
    biscuit.FAILED: ("Stopped", "Node mode stopped.", "bad"),
    biscuit.OFF: ("Off", "", ""),
}
WORDS = {
    BISCUIT: dict(_SHARED, **{
        biscuit.SEARCHING: ("Waiting", "Search for nodes in the Biscuit manager app and add this one. It shows as a "
                            "Pager.", "warn"),
        biscuit.JOINED: ("Joined", "Start a wardrive on the Biscuit to scan 6 GHz for it.", "warn"),
        biscuit.SCANNING: ("Scanning", "Scanning 6 GHz for the Biscuit.", "ok"),
        biscuit.SECURE: ("Secure mode", "Set the Biscuit to Extended node mode.", "bad"),
        biscuit.OLD: ("Old firmware", "This Biscuit takes no 6 GHz nodes. Update it to v1.7.0 or newer.", "warn"),
    }),
    JCMK: dict(_SHARED, **{
        jcmk.PAIRING: ("Pick a core", "The cores that answer are listed. Pick yours and press Pair.", "warn"),
        jcmk.SEARCHING: ("Waiting", "Set the core to Core mode with ESP-NOW encryption off.", "warn"),
        jcmk.SCANNING: ("Scanning", "Scanning 6 GHz for the core. It lists this node as 6G EXT.", "ok"),
        jcmk.SECURE: ("Encryption on", "Turn ESP-NOW encryption off on the core. Its 6 GHz nodes need it off.", "bad"),
        jcmk.UNCONFIRMED: ("Not confirmed", "The core confirms nothing. Turn its encryption off, or update it to "
                           "v2.4.1 or newer.", "warn"),
    }),
}


def link_notice(status):
    """Missing link evidence, in words, or "". It never counts as a failed join: some drivers hide it."""
    if status["state"] in (biscuit.OFF, biscuit.STOPPING, biscuit.FAILED):
        return ""
    if status.get("ack_support") is False:
        return "Adapter ACK unavailable"
    age, ack = status.get("last_contact_age"), status.get("last_ack_age")
    if status["state"] in (biscuit.JOINED, biscuit.SCANNING) and isinstance(age, (int, float)) and age >= 10 and \
            (ack is None or isinstance(ack, (int, float)) and ack >= 10):
        return "No recent core reply"
    return ""


class CountryHold:
    """Keeps the Wi-Fi country a node started with.

    Linux takes the country of the network it is on, and goes back to the one it booted with when that network is out
    of reach. That can switch 6 GHz off in the middle of a run, and the node would go on without hearing anything."""

    def __init__(self, cfg, read=None, connect=None):
        self.cfg, self.code, self.asked = cfg, "", None
        self.read, self.connect = read or self._kernel, connect or radio_helper.connect

    @staticmethod
    def _kernel():
        from quartermaster.radio import nl80211
        link = nl80211.Netlink()
        try:
            return nl80211.country(link)
        finally:
            link.close()

    def start(self):
        """The country from Settings, as at the start of the app, then what Linux really runs with."""
        from . import country
        self.code, self.asked = "", self.cfg.get("country")
        country.apply(self.cfg, connect=self.connect)
        code = self.read()
        self.code = code if len(code) == 2 and code.isalpha() else ""      # "00" and "99" are nobody's choice

    def hold(self):
        """True when Linux had changed it and it was put back."""
        if self.cfg.get("country") != self.asked:       # another one was picked in Settings meanwhile
            self.start()
            return False
        if not self.code or self.read() == self.code:
            return False
        client, _, _ = self.connect()
        if client is None:
            return False
        try:
            return bool(client.request("set_country", country=self.code, replace=True, timeout=10).get("changed"))
        finally:
            client.close()


class NodeModes:
    """Both node modes, and the rules between them and the scans."""

    def __init__(self, cfg, busy, connect=None, country=None, windows=WINDOWS):
        """busy() says what scans now ("the wardrive", "Recon") or ""."""
        self.cfg, self.busy, self.windows = cfg, busy, windows
        self.connect = connect or radio_helper.connect
        self.country = country if country is not None else CountryHold(cfg)
        self.links = {BISCUIT: biscuit.BiscuitLink(device="pi", diy=True, connect=self._connect),
                      JCMK: jcmk.JcmkLink(diy=True, connect=self._connect)}
        self._told = {kind: biscuit.OFF for kind in self.links}

    def _connect(self):
        """On the link's own thread, before it looks for an adapter: 6 GHz needs a country that allows it."""
        try:
            self.country.start()
        except Exception:
            faults.note("Wi-Fi country for a node mode")
        return self.connect()

    @property
    def running(self):
        """The kind that runs, or ""."""
        return next((kind for kind, link in self.links.items() if link.running), "")

    def blocks(self):
        """Why no scan can start now, or ""."""
        kind = self.running
        return "%s node mode is on. Stop it on the Nodes page first." % NAMES[kind] if kind else ""

    def refusal(self, kind):
        """Why this mode cannot start now, or ""."""
        if self.windows:
            return LINUX_ONLY
        other = self.running
        if other:
            return "" if other == kind else "Stop the %s node first: one node mode at a time." % NAMES[other]
        scan = self.busy()
        return "Stop %s first: node mode scans 6 GHz only." % scan if scan else ""

    def start(self, kind):
        """Start a mode. Returns "", or words saying why not."""
        why = self.refusal(kind)
        link = self.links[kind]
        if why or link.running:
            return why
        if kind == BISCUIT:
            link.tag = self.cfg.get("biscuit_name") == "quartermaster"
        else:
            link.core = jcmk.core_address(self.cfg.get("jcmk_core"))
        if link.start():
            self._told[kind] = biscuit.STARTING
            threading.Thread(target=self._hold, args=(link,), daemon=True, name="node-country").start()
        return ""

    def _hold(self, link):
        thread = link._thread
        while thread.is_alive():
            thread.join(HOLD_EVERY)
            if not link.running or link.state == biscuit.STARTING:
                continue
            try:
                self.country.hold()
            except Exception:
                faults.note("Wi-Fi country for a node mode")

    def stop(self, kind=None, wait=False):
        for name, link in self.links.items():
            if kind in (None, name):
                link.stop(wait=wait)

    def pair(self, core):
        """Join this core of those that answer. The caller keeps it in the settings as jcmk_core."""
        return self.links[JCMK].pair(core)

    def status(self, kind):
        """The link's status with the words for it: word, detail, tone and notice."""
        link = self.links[kind]
        status = link.status()
        word, detail, tone = WORDS[kind].get(status["state"], WORDS[kind][biscuit.FAILED])
        if status["state"] == biscuit.FAILED and status["error"]:
            detail = status["error"]
        return dict(status, word=word, detail=detail, tone=tone, notice=link_notice(status), running=link.running)

    def reports_as(self):
        """What the node tells the Biscuit it is: what is really sent while it runs, else what the setting asks."""
        link = self.links[BISCUIT]
        if link.running:
            return link.firmware
        return biscuit.FIRMWARE + (biscuit.TAG if self.cfg.get("biscuit_name") == "quartermaster" else "")

    def news(self):
        """Words for a mode that stopped by itself since the last call, or ""."""
        out = ""
        for kind, link in self.links.items():
            state = link.state
            if state == biscuit.FAILED != self._told[kind]:
                out = "%s node: %s" % (NAMES[kind], link.error or "stopped.")
            self._told[kind] = state
        return out
