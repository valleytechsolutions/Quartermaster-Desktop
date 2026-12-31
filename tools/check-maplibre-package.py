"""Run the offscreen packaged renderer without hiding its native render surface."""

import argparse
import json
import os
from pathlib import Path
import subprocess

WINDOWS = os.name == "nt"


def run(executable, report, log, timeout=90):
    report, log = Path(report).resolve(), Path(log).resolve()
    report.parent.mkdir(parents=True, exist_ok=True)
    log.parent.mkdir(parents=True, exist_ok=True)
    report.unlink(missing_ok=True)  # a stale successful report cannot validate a failed child
    flags = getattr(subprocess, "CREATE_NO_WINDOW", 0x08000000) if WINDOWS else 0
    env = dict(os.environ, QT_QPA_PLATFORM="offscreen")
    timed_out = False
    with log.open("wb") as output:
        # SW_HIDE / STARTF_USESHOWWINDOW can stop Chromium's animation frames.
        # CREATE_NO_WINDOW suppresses a console; Qt's offscreen platform prevents
        # a visible application window without hiding its internal render surface.
        proc = subprocess.Popen([str(executable), "--check-maplibre", "--out", str(report)],
                                env=env, stdout=output, stderr=subprocess.STDOUT, creationflags=flags)
        try:
            proc.wait(timeout=timeout)
        except subprocess.TimeoutExpired:
            timed_out = True
            if WINDOWS:
                try:
                    subprocess.run(["taskkill.exe", "/PID", str(proc.pid), "/T", "/F"],
                                   stdout=output, stderr=subprocess.STDOUT, creationflags=flags, timeout=10)
                except (OSError, subprocess.TimeoutExpired) as exc:
                    output.write(("Process-tree cleanup failed: %s\n" % type(exc).__name__).encode())
            if proc.poll() is None:
                proc.kill()
            proc.wait(timeout=10)
    try:
        result = json.loads(report.read_text(encoding="utf-8"))
        if not isinstance(result, dict):
            raise ValueError("not an object")
    except (OSError, ValueError):
        result = {"passed": False, "error": "Renderer did not produce a valid report"}
    result.update(process_exit_code=proc.returncode, process_timed_out=timed_out)
    valid = proc.returncode == 0 and not timed_out and result.get("passed") is True
    valid = valid and result.get("pixels") == [24, 64, 47, 255]
    if not valid:
        result["passed"] = False
        result.setdefault("error", "Packaged renderer check failed")
    report.write_text(json.dumps(result, indent=2) + "\n", encoding="utf-8")
    print(json.dumps(result, indent=2))
    if not valid:
        # Native diagnostics go to disk during execution instead of accumulating
        # an unbounded in-memory pipe. Show only the tail in the CI job log.
        with log.open("rb") as output:
            output.seek(max(0, log.stat().st_size - 16384))
            print(output.read().decode("utf-8", errors="replace"))
    return 0 if valid else 1


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("executable", type=Path)
    parser.add_argument("--report", type=Path, required=True)
    parser.add_argument("--log", type=Path, required=True)
    args = parser.parse_args()
    return run(args.executable, args.report, args.log)


if __name__ == "__main__":
    raise SystemExit(main())
