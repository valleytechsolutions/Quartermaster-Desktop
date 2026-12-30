"""Prepare reviewed docs for a separate GitHub wiki checkout; never push or delete pages."""
import argparse
from pathlib import Path
import re

REPO = "https://github.com/valleytechsolutions/Quartermaster-Desktop"
RAW = "https://raw.githubusercontent.com/valleytechsolutions/Quartermaster-Desktop/main/"
ROOT = Path(__file__).resolve().parents[1]


def target(match):
    value = match.group(1)
    if value.startswith(("https://", "http://", "#")):
        return match.group(0)
    if value.startswith("../"):
        return "](" + REPO + "/blob/main/" + value[3:] + ")"
    if value.startswith(("screenshots/", "media/")):
        return "](" + RAW + "docs/" + value + ")"
    path, sep, anchor = value.partition("#")
    if path.endswith(".md"):
        return "](" + path[:-3] + (sep + anchor if sep else "") + ")"
    return match.group(0)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("checkout", type=Path)
    args = parser.parse_args()
    destination = args.checkout.resolve()
    if destination == ROOT or ROOT in destination.parents:
        parser.error("Use a separate wiki checkout, outside the application repository")
    destination.mkdir(parents=True, exist_ok=True)
    pages = sorted((ROOT / "docs").glob("*.md"))
    for source in pages:
        text = re.sub(r"\]\(([^)]+)\)", target, source.read_text(encoding="utf-8"))
        (destination / source.name).write_text(text, encoding="utf-8", newline="\n")
    print(f"Prepared {len(pages)} pages; review and publish the wiki checkout separately.")


if __name__ == "__main__":
    main()
