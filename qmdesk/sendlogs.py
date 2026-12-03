"""Uploads you ask for: one log, the logs you picked, or every log a site still lacks.

The engine's Uploader sends every finished log on its own (when Automatic upload is on) and on Upload now. This
adds sending only the logs you name, first and right away, even with Automatic upload off, and a ticket for each
ask so the Logs page can say how it went once the pass that took it is over. No Qt here.

A file you ask for again is given another chance: a site that refused it before is tried once more, and a site
whose key was refused is tried again too (the key may have been fixed since).
"""

import threading

from quartermaster import accounts as keys, uploads

# What the Logs page shows in a site's cell for a file.
SENT, REFUSED, WAITING, NO_KEY, NOT_FOR, SENDING, QUEUED = ("sent", "refused", "waiting", "no key", "", "sending",
                                                            "queued")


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
        files = super().logs()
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
        return {path.name for path in super().logs()}

    def pending(self, accounts=None):
        """The sendable logs that a site with a key still lacks (refused ones included: Upload all tries again)."""
        accounts = accounts if accounts is not None else keys.load(self.accounts_path)
        ready = keys.ready(accounts)
        return [path.name for path in super().logs()
                if any(s in ready and self.ledger.state(path.name, s) not in (uploads.DONE, uploads.DUPLICATE,
                                                                               uploads.NOTHING)
                       for s in uploads.sites(path.name))]

    def cells(self, name, accounts=None):
        """Per site, what to show for this log: SENT, REFUSED (with why), WAITING, NO_KEY, SENDING, QUEUED or NOT_FOR.
        Returns {service: (word, detail)}."""
        accounts = accounts if accounts is not None else keys.load(self.accounts_path)
        current = self.current
        queued = name in self.asked()
        out = {}
        for service in uploads.SERVICES:
            entry = self.ledger.entry(name, service)
            state = entry.get("state", "")
            if service not in uploads.sites(name) or state == uploads.NOTHING:
                out[service] = (NOT_FOR, entry.get("detail", ""))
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
