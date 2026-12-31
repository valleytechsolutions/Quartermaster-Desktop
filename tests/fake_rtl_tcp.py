"""Stands in for rtl_tcp in the tests: the same words, the same 12-byte greeting, the same commands, and the demo's
band for samples. Every command it is sent is written to the file named by FAKE_RTL_TCP_LOG.

FAKE_RTL_TCP_MODE: "busy" ends as rtl_tcp does when another program has the stick; "unplug" ends after half a second
of samples."""

import os
from pathlib import Path
import socket
import struct
import sys
import threading
import time

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from qmdesk import sdrdemo  # noqa: E402


def main():
    args = sys.argv[1:]

    def option(flag, other):
        return args[args.index(flag) + 1] if flag in args else other
    mode = os.environ.get("FAKE_RTL_TCP_MODE", "")
    print("Found 1 device(s):\n  0:  Realtek, RTL2838UHIDIR, SN: 00000001\n\nUsing device 0", flush=True)
    if mode == "busy":
        print("usb_claim_interface error -6\nFailed to open rtlsdr device #0.", flush=True)
        return 1
    state = {"center": int(option("-f", 100e6)), "rate": int(option("-s", 2048000))}
    server = socket.socket()
    server.bind((option("-a", "127.0.0.1"), int(option("-p", 1234))))
    server.listen(1)
    client, _where = server.accept()
    client.sendall(b"RTL0" + struct.pack(">II", 5, 29))

    def obey():
        with open(os.environ["FAKE_RTL_TCP_LOG"], "a") as log:
            while True:
                head = client.recv(5, socket.MSG_WAITALL)
                if len(head) < 5:
                    return
                command, value = struct.unpack(">BI", head)
                log.write("%d %d\n" % (command, value))
                log.flush()
                if command == 1:
                    state["center"] = value
                elif command == 2:
                    state["rate"] = value
    threading.Thread(target=obey, daemon=True).start()
    air, at, due = sdrdemo.Air(), 0, time.monotonic()
    began = due
    while True:
        rate = state["rate"]
        count = rate // 50
        try:
            client.sendall(air.block(state["center"], rate, at, count))
        except OSError:
            return 0
        at += count
        due += 0.02
        time.sleep(max(0.0, due - time.monotonic()))
        if mode == "unplug" and time.monotonic() - began > 0.5:
            print("cb transfer status: 5, canceling...", flush=True)
            return 1


if __name__ == "__main__":
    sys.exit(main())
