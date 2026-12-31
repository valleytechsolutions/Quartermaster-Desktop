"""Updates the portable Windows app from inside the app.

Windows cannot replace a program while it runs, so an update never touches the copy in use. The new release is
downloaded, checked against the size and SHA-256 GitHub gives for it, unpacked into a folder of its own and started
once with --check. Only when all of that worked do the shortcuts move to it and the app reopen in it. The version
before stays on the disk, so a failed or unwanted update always leaves one that works."""

import hashlib
import json
import os
from pathlib import Path, PurePosixPath
import shutil
import subprocess
import sys
import threading
import time
import urllib.error
import urllib.request
import zipfile

from quartermaster import updates_check

from . import WINDOWS, __version__

REPO = "valleytechsolutions/Quartermaster-Desktop"
RELEASE = "https://api.github.com/repos/%s/releases/tags/v%%s" % REPO
DOWNLOADS = "https://github.com/%s/releases/download/" % REPO
ASSET = "Quartermaster-Desktop-Windows-x64.zip"
TOP = "Quartermaster-Desktop"              # the one folder inside the ZIP
EXE = "Quartermaster-Desktop.exe"
MARK = ".installed-by-update"              # in folders this module made: the only ones it ever removes
PARTIAL = ".update-"                       # an unfinished update's folder starts with this
BLOCK = 1 << 18
LARGEST = 2 << 30                          # neither the ZIP nor what it unpacks to may be bigger than this
CHECK_TIMEOUT = 180
NO_WINDOW = getattr(subprocess, "CREATE_NO_WINDOW", 0)


class UpdateError(Exception):
    """Why an update stopped, in words for the user."""


class Cancelled(Exception):
    """The app is closing."""


def supported():
    """Only the packaged app can replace itself: a source checkout is updated with git."""
    return WINDOWS and bool(getattr(sys, "frozen", False))


def home():
    """Where versions are installed, one folder each. Per user, so no administrator prompt."""
    return Path(os.environ.get("LOCALAPPDATA") or Path.home() / "AppData" / "Local") / "Programs" / \
        "Quartermaster Desktop"


def find_asset(version, opener=updates_check.fetch):
    """(url, size, sha256) of a release's Windows ZIP."""
    try:
        release = json.loads(opener(RELEASE % version, __version__).decode("utf-8"))
        asset = next((a for a in release["assets"] if a["name"] == ASSET), None)
        if asset is None:
            raise UpdateError("Version %s has no Windows download yet. Try again in a few minutes." % version)
        url, size = asset["browser_download_url"], asset["size"]
        kind, _, digest = (asset.get("digest") or "").partition(":")
    except urllib.error.HTTPError as exc:
        raise UpdateError("GitHub did not answer (error %d). Try again in a few minutes." % exc.code) from exc
    except OSError as exc:
        raise UpdateError("Could not reach GitHub. Is the internet connected?") from exc
    except (ValueError, KeyError, TypeError, AttributeError) as exc:
        raise UpdateError("GitHub's answer about version %s could not be read." % version) from exc
    if not isinstance(url, str) or not url.lower().startswith(DOWNLOADS.lower()):
        raise UpdateError("The download for version %s is not where releases are kept." % version)
    if type(size) is not int or not 0 < size <= LARGEST:
        raise UpdateError("The download for version %s has an unexpected size." % version)
    if kind != "sha256" or len(digest) != 64:
        raise UpdateError("GitHub gave no checksum for version %s, so it was not installed." % version)
    return url, size, digest.lower()


def _open(url):
    request = urllib.request.Request(url, headers={"User-Agent": "Quartermaster/%s" % __version__})
    return urllib.request.urlopen(request, timeout=30)


def download(url, size, digest, target, progress, stopped, opener=_open):
    """Save url as target. It must be exactly the size and SHA-256 expected."""
    got, seen = hashlib.sha256(), 0
    try:
        with opener(url) as response, open(target, "wb") as out:
            while True:
                if stopped.is_set():
                    raise Cancelled
                block = response.read(BLOCK)
                if not block:
                    break
                seen += len(block)
                if seen > size:
                    break
                got.update(block)
                try:
                    out.write(block)
                except OSError as exc:
                    raise UpdateError("The download could not be saved: %s" % (exc.strerror or exc)) from exc
                progress(seen / size)
    except OSError as exc:
        raise UpdateError("The download was interrupted. Check the internet connection and press Update again.") \
            from exc
    if seen != size or got.hexdigest() != digest:
        raise UpdateError("The download did not arrive intact, so it was not installed. Press Update again.")


def unpack(archive, folder, progress, stopped):
    """Unpack the ZIP's one folder as `folder`."""
    try:
        with zipfile.ZipFile(archive) as z:
            members = z.infolist()
            total = sum(m.file_size for m in members)
            if total > LARGEST:
                raise UpdateError("The download is bigger than it should be, so it was not installed.")
            done = 0
            for m in members:
                parts = PurePosixPath(m.filename).parts
                if not parts or parts[0] != TOP or any(p == ".." or set(p) & set('\\:') for p in parts):
                    raise UpdateError("The download holds something unexpected, so it was not installed.")
                target = folder.joinpath(*parts[1:])
                if m.is_dir():
                    target.mkdir(parents=True, exist_ok=True)
                    continue
                target.parent.mkdir(parents=True, exist_ok=True)
                with z.open(m) as source, open(target, "wb") as out:
                    while True:
                        if stopped.is_set():
                            raise Cancelled
                        block = source.read(BLOCK)
                        if not block:
                            break
                        out.write(block)
                        done += len(block)
                        progress(done / max(1, total))
    except (zipfile.BadZipFile, EOFError, NotImplementedError) as exc:
        raise UpdateError("The download could not be unpacked. Press Update again.") from exc
    except OSError as exc:
        raise UpdateError("The new version could not be unpacked: %s" % (exc.strerror or exc)) from exc
    if not (folder / EXE).is_file():
        raise UpdateError("The download has no app in it, so it was not installed.")


def environment():
    """For starting another copy of the app from this one: it must unpack and find its own libraries."""
    return dict(os.environ, PYINSTALLER_RESET_ENVIRONMENT="1")


def starts(exe, run=subprocess.run):
    """Whether this copy of the app loads on this computer."""
    try:
        return run([str(exe), "--check"], cwd=str(Path(exe).parent), env=environment(), stdin=subprocess.DEVNULL,
                   stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, timeout=CHECK_TIMEOUT,
                   creationflags=NO_WINDOW).returncode == 0
    except (OSError, subprocess.SubprocessError):
        return False


def _rename(source, target, tries=20):
    """A virus scanner holds new files open for a moment, and Windows then refuses the rename."""
    for left in range(tries, 0, -1):
        try:
            source.rename(target)
            return
        except OSError as exc:
            if left == 1:
                raise UpdateError("The new version could not be put in place: %s" % (exc.strerror or exc)) from exc
            time.sleep(0.5)


# Every shortcut a user may start the app from: the desktop, the Start menu and what is pinned to the taskbar. Only
# those that open the copy now running, or another version in the folder updates install to, change. One with that
# version's number in its own name was made to go back to it, so it stays. The paths
# come through the environment, so no name in them is ever read as PowerShell.
SHORTCUTS = r"""
$ErrorActionPreference = 'Stop'
$old = $env:QM_UPDATE_OLD; $new = $env:QM_UPDATE_NEW
$root = Split-Path -Parent (Split-Path -Parent $new)
$folders = if ($env:QM_UPDATE_FOLDER) { @($env:QM_UPDATE_FOLDER) } else { @(
    [Environment]::GetFolderPath('Desktop'), [Environment]::GetFolderPath('Programs'),
    [Environment]::GetFolderPath('Startup'),
    (Join-Path $env:APPDATA 'Microsoft\Internet Explorer\Quick Launch')) }
$shell = New-Object -ComObject WScript.Shell
$failed = 0
$links = $folders | Where-Object { $_ -and (Test-Path -LiteralPath $_) } |
    ForEach-Object {
        $deep = $_ -ne [Environment]::GetFolderPath('Desktop')      # a desktop may hold whole projects
        Get-ChildItem -LiteralPath $_ -Filter *.lnk -Recurse:$deep -Force -ErrorAction SilentlyContinue
    } |
    Sort-Object FullName -Unique
foreach ($file in $links) {
    try {
        $link = $shell.CreateShortcut($file.FullName)
        $was = $link.TargetPath
        if (-not $was -or (Split-Path -Leaf $was) -ne (Split-Path -Leaf $new)) { continue }
        $folder = Split-Path -Parent $was
        if ($was -ne $old) {
            if ((Split-Path -Parent $folder) -ne $root) { continue }
            if ($file.BaseName.Contains((Split-Path -Leaf $folder))) { continue }
        }
        $link.TargetPath = $new
        if ($link.WorkingDirectory -eq $folder) { $link.WorkingDirectory = Split-Path -Parent $new }
        $icon = $link.IconLocation
        if ($icon.StartsWith($was, [StringComparison]::OrdinalIgnoreCase)) {
            $link.IconLocation = $new + $icon.Substring($was.Length)
        }
        $link.Save()
    } catch { $failed++ }
}
exit [int]($failed -gt 0)
"""


def move_shortcuts(old, new, folder=None, run=subprocess.run):
    """Point the user's shortcuts at the new copy. False when one could not be changed."""
    shell = Path(os.environ.get("SystemRoot") or r"C:\Windows") / "System32" / "WindowsPowerShell" / "v1.0" / \
        "powershell.exe"
    env = dict(os.environ, QM_UPDATE_OLD=str(old), QM_UPDATE_NEW=str(new), QM_UPDATE_FOLDER=str(folder or ""))
    try:
        return run([str(shell), "-NoProfile", "-NonInteractive", "-Command", SHORTCUTS], env=env,
                   stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, timeout=60,
                   creationflags=NO_WINDOW).returncode == 0
    except (OSError, subprocess.SubprocessError):
        return False


def tidy(root, keep):
    """Remove what earlier updates left: unfinished ones, and versions installed by an update other than those in
    `keep`. A folder the user made is never touched, and one still in use cannot be renamed, so it stays."""
    keep = {os.path.normcase(str(Path(k).resolve())) for k in keep}
    try:
        folders = [f for f in root.iterdir() if f.is_dir() and not f.is_symlink()]
    except OSError:
        return
    for f in folders:
        if os.path.normcase(str(f.resolve())) in keep:
            continue
        try:
            if not f.name.startswith(PARTIAL):
                if not (f / MARK).is_file():
                    continue
                gone = root / ("%sold-%s" % (PARTIAL, f.name))
                f.rename(gone)
                f = gone
            shutil.rmtree(f, ignore_errors=True)
        except OSError:
            continue


def install(version, progress=lambda words, part: None, stopped=None, root=None, current=None,
            opener=updates_check.fetch, reader=_open, check=starts, shortcuts=move_shortcuts):
    """Install `version` beside the running copy. (its exe, whether every shortcut moved). Raises UpdateError with
    the reason, or Cancelled; either way the running copy and its shortcuts are as they were."""
    if updates_check.version_key(version) is None or set(version) & set('/\\:*?"<>|'):
        raise UpdateError("GitHub gave a version number that could not be read.")
    stopped = stopped or threading.Event()
    root, current = Path(root or home()), Path(current or sys.executable).resolve()
    progress("download", 0.0)
    url, size, digest = find_asset(version, opener)
    work = root / ("%s%d" % (PARTIAL, os.getpid()))
    try:
        try:
            root.mkdir(parents=True, exist_ok=True)
            tidy(root, [current.parent])
            shutil.rmtree(work, ignore_errors=True)
            work.mkdir()
            free = shutil.disk_usage(root).free
        except OSError as exc:
            raise UpdateError("The update folder could not be made: %s" % (exc.strerror or exc)) from exc
        if free < size * 4:              # the ZIP, and about two and a half times as much unpacked
            raise UpdateError("There is not enough free disk space: the update needs about %.1f GB." % (size * 4 / 1e9))
        archive, fresh = work / "app.zip", work / "app"
        download(url, size, digest, archive, lambda part: progress("download", part), stopped, reader)
        unpack(archive, fresh, lambda part: progress("install", part), stopped)
        tools = current.parent / "tools"         # receiver programs may be kept beside the app
        try:
            if tools.is_dir():
                shutil.copytree(tools, fresh / "tools", dirs_exist_ok=True)
            (fresh / MARK).write_text(version + "\n", encoding="utf-8")
        except (OSError, shutil.Error) as exc:
            raise UpdateError("The tools folder beside the app could not be copied to the new version.") from exc
        progress("check", 1.0)
        if not check(fresh / EXE):
            raise UpdateError("Version %s did not start on this computer, so you stay on the one you have." % version)
        if stopped.is_set():
            raise Cancelled
        # A folder of this name may be one the user unpacked, or the very copy that is running: leave it alone.
        target, n = root / version, 2
        while target.exists():
            target, n = root / ("%s-%d" % (version, n)), n + 1
        _rename(fresh, target)
        exe = target / EXE
        return exe, shortcuts(current, exe)
    finally:
        shutil.rmtree(work, ignore_errors=True)


class Installer:
    """Runs one install in the background. progress(words, part) and done(exe, moved, error) come from its thread."""

    def __init__(self):
        self._stop = threading.Event()
        self._thread = None

    @property
    def running(self):
        return self._thread is not None and self._thread.is_alive()

    def start(self, version, progress, done, work=install):
        if self.running:
            return False

        def run():
            try:
                exe, moved = work(version, progress, self._stop)
            except Cancelled:
                return
            except UpdateError as exc:
                done(None, False, str(exc))
            except Exception as exc:
                done(None, False, "The update stopped: %s." % type(exc).__name__)
            else:
                done(exe, moved, None)

        self._thread = threading.Thread(target=run, daemon=True, name="windows-update")
        self._thread.start()
        return True

    def stop(self):
        self._stop.set()
