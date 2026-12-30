"""Uploads you ask for: one log, the logs you picked, or every log a site still lacks.

The engine's Uploader sends every finished log on its own (when Automatic upload is on) and on Upload now. This
adds sending only the logs you name, first and right away, even with Automatic upload off, and a ticket for each
ask so the Logs page can say how it went once the pass that took it is over. No Qt here.

A file you ask for again is given another chance: a site that refused it before is tried once more, and a site
whose key was refused is tried again too (the key may have been fixed since).

Only what this computer wardrove is ever uploaded. Imported logs (Logs › Import, kept in logs/imported/) never are,
and neither is a WiGLE log someone copied into the logs folder by hand from another device: its first line names the
app that made it, and only "Quartermaster Desktop" logs go. The device that made a log most likely uploaded it
already, and the same drive twice would count twice on WiGLE and the war sites.
"""

import gzip
import threading

from quartermaster import accounts as keys, unlocated, uploads, wigle

DISPLAY_LIMIT = 4096

# What the Logs page shows in a site's cell for a file.
SENT, REFUSED, WAITING, NO_KEY, NOT_FOR, SENDING, QUEUED = ("sent", "refused", "waiting", "no key", "", "sending",
                                                            "queued")
OTHER_DEVICE = "Made on another device, so it is not uploaded from here: that device most likely uploaded it already"
OWN_APP = "appRelease=Quartermaster Desktop"


def made_here(path):
    """True for a WiGLE log this app wrote (its first line says so); anything else that is not a WiGLE log (aircraft,
    mesh) is left to the engine. A log that cannot be read counts as not made here."""
    name = path.name
    if ".wigle.csv" not in name:
        return True
    try:
        with (gzip.open(path, "rt", encoding="utf-8", errors="replace") if name.endswith(".gz")
              else open(path, encoding="utf-8", errors="replace")) as f:
            first = f.readline(2048)
    except OSError:
        return False
    if not first.startswith("WigleWifi"):
        return False
    return any(part.strip().startswith(OWN_APP) for part in first.split(","))


class Uploader(uploads.Uploader):
    """uploads.Uploader plus send(names): the named logs go now, before any other, and only they unless Automatic
    upload is on. send() returns a ticket; served(ticket) is True once the pass that took it has ended."""

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self._ask = threading.Lock()
        self._asked = []            # names, in the order they were asked for
        self._everything = False
        self._tickets = 0
        self._served = 0
        self._taking = None         # (names this pass is limited to, or None for all; names to send first)
        self._pass_thread = None
        self._made_here = {}         # name: (size, mtime_ns, answer)

    # Only this computer's own wardriving
    def own(self, files):
        """The files this computer made, from the engine's list (which only looks in the logs folder itself, so
        logs/imported/ is never in it)."""
        out = []
        for path in files:
            try:
                st = path.stat()
            except OSError:
                continue
            got = self._made_here.get(path.name)
            if got is None or got[:2] != (st.st_size, st.st_mtime_ns):
                got = (st.st_size, st.st_mtime_ns, made_here(path))
                self._made_here[path.name] = got
            if got[2]:
                out.append(path)
        return out

    def from_elsewhere(self, name):
        got = self._made_here.get(name)
        if got is None:
            path = self.logs_dir / name
            if path.exists():
                self.own([path])
                got = self._made_here.get(name)
        return got is not None and not got[2]

    # Asking
    def send(self, names=None):
        """Send these logs now (every log a site lacks, when names is None). Returns a ticket for served()."""
        with self._ask:
            self._tickets += 1
            ticket = self._tickets
            if names is None:
                self._everything = True
            else:
                for name in names:
                    if name not in self._asked:
                        self._asked.append(name)
        if names is None:
            self.ledger.reopen()
        else:
            for name in names:
                self.ledger.reopen(name)
        self.blocked.clear()
        self.kick(manual=True)
        return ticket

    def served(self, ticket):
        return self._served >= ticket

    def asked(self):
        """The logs asked for that no pass has taken yet."""
        with self._ask:
            return list(self._asked)

    # The pass
    def run_pass(self):
        with self._ask:
            ticket = self._tickets
            asked, everything = self._asked, self._everything
            self._asked, self._everything = [], False
        limit = None if everything or self.cfg.get("auto_upload", True) or not asked else set(asked)
        self._taking = (limit, asked)
        self._pass_thread = threading.get_ident()
        try:
            return super().run_pass()
        finally:
            self._taking = None
            self._pass_thread = None
            self._served = max(self._served, ticket)

    def logs(self):
        """In a pass: the logs asked for go first, and alone when Automatic upload is off. Otherwise as the engine."""
        files = self.own(super().logs())
        taking = self._taking
        if taking is None or self._pass_thread != threading.get_ident():
            return files
        limit, first = taking
        if limit is not None:
            files = [p for p in files if p.name in limit]
        order = {name: i for i, name in enumerate(first)}
        return sorted(files, key=lambda p: order.get(p.name, len(order)))

    # What the page shows
    def sendable(self):
        """The names of the logs that can go somewhere: finished, with rows, and of a kind some site takes."""
        return {path.name for path in self.own(super().logs())}

    def pending(self, accounts=None):
        """The sendable logs that a site with a key still lacks (refused ones included: Upload all tries again)."""
        accounts = accounts if accounts is not None else keys.load(self.accounts_path)
        return self.pending_for([path.name for path in self.own(super().logs())], accounts)

    def pending_for(self, names, accounts):
        ready = keys.ready(accounts)
        return [name for name in names
                if any(s in ready and self.ledger.state(name, s) not in (uploads.DONE, uploads.DUPLICATE,
                                                                          uploads.NOTHING)
                       for s in uploads.sites(name))]

    def display(self, files, accounts, previous):
        """Cache only the header and row checks for unchanged files. Never used to decide what to send."""
        cache, cells, names = {}, {}, []
        for f in files:
            name = f["name"]
            if f.get("imported") is not None:
                cells[name] = {}
                continue
            elsewhere = False
            if f["kind"] != "LoRa packets" and not f["active"]:
                info = previous.get(name)
                if info is None or info[0] != f["stamp"]:
                    own = made_here(f["path"])
                    rows = f["kind"] != "Wi-Fi + BT" or wigle.data_rows(f["path"], limit=1)
                    info = f["stamp"], own, rows
                if len(cache) < DISPLAY_LIMIT and info[2] is not None:
                    cache[name] = info
                elsewhere = not info[1]
                if info[1] and info[2]:
                    names.append(name)
            cells[name] = self.cells(name, accounts, elsewhere)
        names.reverse()             # oldest first, like logs()
        if keys.ready(accounts):
            status = self.status_for(names, accounts)
            pending = self.pending_for(names, accounts)
        else:
            status = {"keys": 0, "waiting": 0, "uploading": self.current is not None}
            pending = []
        return files, cache, cells, set(names), status, pending

    def cells(self, name, accounts=None, elsewhere=None):
        """Per site, what to show for this log: SENT, REFUSED (with why), WAITING, NO_KEY, SENDING, QUEUED or NOT_FOR.
        Returns {service: (word, detail)}."""
        accounts = accounts if accounts is not None else keys.load(self.accounts_path)
        current = self.current
        queued = name in self.asked()
        out = {}
        if elsewhere is None:
            elsewhere = self.from_elsewhere(name)
        for service in uploads.SERVICES:
            if elsewhere and service in uploads.sites(name):
                out[service] = (NOT_FOR, OTHER_DEVICE)
                continue
            entry = self.ledger.entry(name, service)
            state = entry.get("state", "")
            if service not in uploads.sites(name) or state == uploads.NOTHING:
                out[service] = (NOT_FOR, "Local recording without GPS; never uploaded" if unlocated.is_local(name)
                                else entry.get("detail", ""))
            elif current == (name, service):
                out[service] = (SENDING, "")
            elif state in (uploads.DONE, uploads.DUPLICATE):
                out[service] = (SENT, entry.get("detail", ""))
            elif not keys.configured(accounts, service):
                out[service] = (NO_KEY, "")
            elif queued:
                out[service] = (QUEUED, "")
            elif state == uploads.REJECTED:
                out[service] = (REFUSED, entry.get("detail", ""))
            else:
                out[service] = (WAITING, entry.get("detail", "") if state in (uploads.AUTH, uploads.RETRY) else "")
        return out


def outcome_words(uploader, names, accounts=None):
    """After an ask is served: one line on how it went, and a colour key ("ok", "warn", "bad")."""
    accounts = accounts if accounts is not None else keys.load(uploader.accounts_path)
    sent, refused, waiting, why = 0, 0, 0, []
    to = []
    for name in names:
        cells = uploader.cells(name, accounts)
        words = [w for w, _d in cells.values() if w not in (NOT_FOR, NO_KEY)]
        if not words:
            continue
        if all(w == SENT for w in words):
            sent += 1
        elif any(w == REFUSED for w in words):
            refused += 1
        else:
            waiting += 1
        for service, (word, detail) in cells.items():
            if word == SENT and keys.SERVICE_NAMES[service] not in to:
                to.append(keys.SERVICE_NAMES[service])
            if word in (REFUSED, WAITING) and detail and detail not in why:
                why.append(detail)
    total = sent + refused + waiting
    if not total:
        return "no site with a key takes %s" % ("it" if len(names) == 1 else "them"), "warn"
    if len(names) == 1 and total == 1:
        if sent:
            return "Uploaded to %s" % _join(to), "ok"
        return (why[0] if why else "no answer yet, it stays in line"), ("bad" if refused else "warn")
    parts = []
    if sent:
        parts.append("%d uploaded" % sent)
    if refused:
        parts.append("%d refused" % refused)
    if waiting:
        parts.append("%d still waiting" % waiting)
    line = ", ".join(parts) + (". %s" % why[0] if why else "")
    return line, ("ok" if not refused and not waiting else "bad" if refused and not sent else "warn")


def _join(names):
    return names[0] if len(names) == 1 else ", ".join(names[:-1]) + " and " + names[-1]
