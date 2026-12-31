"""Runs the Update button's steps on a Windows package that was just built, in a temporary folder: download (from the
file), check, unpack, start the app with --check, and move a real shortcut. Usage: check-windows-update.py ZIP"""

import hashlib
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from qmdesk import winupdate  # noqa: E402

READ = "$l = (New-Object -ComObject WScript.Shell).CreateShortcut($env:QM_LINK); "


def powershell(script, **env):
    return subprocess.run(["powershell", "-NoProfile", "-NonInteractive", "-Command", script], check=True, text=True,
                          capture_output=True, env=dict(os.environ, **env)).stdout.strip()


def main(archive):
    archive = Path(archive).resolve()
    digest = hashlib.sha256(archive.read_bytes()).hexdigest()
    release = {"assets": [{"name": winupdate.ASSET, "size": archive.stat().st_size, "digest": "sha256:" + digest,
                           "browser_download_url": winupdate.DOWNLOADS + "v9.9.9/" + winupdate.ASSET}]}
    with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as folder:
        folder = Path(folder).resolve()
        old = folder / "old copy" / winupdate.EXE
        old.parent.mkdir()
        old.write_bytes(b"")
        links = folder / "links"
        links.mkdir()
        earlier, elsewhere = folder / "programs" / "9.9.8" / winupdate.EXE, folder / "mine" / "9.9.7" / winupdate.EXE
        for copy in (earlier, elsewhere):
            copy.parent.mkdir(parents=True)
            copy.write_bytes(b"")
        # The copy in use, a version installed earlier, one kept to go back to, and one unpacked somewhere else.
        made = {"Quartermaster": old, "Start menu": earlier, "Quartermaster 9.9.8": earlier, "Mine": elsewhere}
        for name, target in made.items():
            powershell(READ + "$l.TargetPath = $env:QM_OLD; $l.WorkingDirectory = Split-Path -Parent $env:QM_OLD; "
                       "$l.IconLocation = $env:QM_OLD + ',0'; $l.Save()", QM_LINK=str(links / (name + ".lnk")),
                       QM_OLD=str(target))
        steps = []
        exe, moved = winupdate.install(
            "9.9.9", lambda step, part: steps.append(step), root=folder / "programs", current=old,
            opener=lambda url, current: json.dumps(release).encode(), reader=lambda url: open(archive, "rb"),
            shortcuts=lambda a, b: winupdate.move_shortcuts(a, b, links))
        assert moved, "the shortcut did not move"
        assert exe == folder / "programs" / "9.9.9" / winupdate.EXE and exe.is_file(), exe
        assert list(dict.fromkeys(steps)) == ["download", "install", "check"], set(steps)
        for name, target in {**made, "Quartermaster": exe, "Start menu": exe}.items():
            got = powershell(READ + "$l.TargetPath; $l.WorkingDirectory; $l.IconLocation",
                             QM_LINK=str(links / (name + ".lnk"))).splitlines()
            want = [str(target), str(target.parent), str(target) + ",0"]
            assert [g.lower() for g in got] == [w.lower() for w in want], (name, got)
        assert old.is_file(), "the old copy was touched"
        assert not list((folder / "programs").glob(winupdate.PARTIAL + "*")), "an unfinished folder was left"
        print("Installed, started and linked: %s" % exe.name)


if __name__ == "__main__":
    main(*sys.argv[1:])
