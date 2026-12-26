"""Regenerate docs/media/demo.gif with Python 3.11+ and asciinema agg 1.9.

Run 'python3 scripts/record_demo.py' on macOS or Linux with agg on PATH.
Add '--mp4 /tmp/demo.mp4' to export a silent video with ffmpeg as well.
The cast uses actual stdout, with ANSI colors and timing added for reading.
"""
import argparse
import json
import os
import re
import shlex
import subprocess
import sys
import tempfile
from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]
GIF = ROOT / "docs/media/demo.gif"
WIDTH, HEIGHT = 84, 22
PAGES = (
    (0, ["start", "--data", "~/mail-demo"]),
    (12, ["resume", "--data", "~/mail-demo"]),
    (28, ["resume", "--data", "~/mail-demo", "--without-late"]),
)
CLEAR = "\033[?25l\033[2J\033[H\r\n  "
BLUE = "1;38;2;146;201;255"
MINT = "1;38;2;132;220;208"
GOLD = "1;38;2;253;206;123"
GREEN = "1;38;2;143;224;160"


def color(text, code):
    return f"\033[{code}m{text}\033[0m"


def highlight(line):
    if line.startswith("RESULT"):
        return color(line, GOLD if "1 late" in line else GREEN)
    if line.startswith("  X5"):
        return color(line, GOLD)
    return re.sub(
        r"^(MAIL STOP KIT|DAY \d+|NEXT|RESUMED|  (?:[A-Z]+|X\d))\b",
        lambda m: color(m[0], MINT if line.startswith(" ") else BLUE),
        line,
    )


def record(home):
    env = {
        "HOME": str(home),
        "PATH": str(Path(sys.executable).parent) + os.pathsep + os.defpath,
        "PYTHONDONTWRITEBYTECODE": "1",
        "TMPDIR": str(home),
    }
    yield {"version": 2, "width": WIDTH, "height": HEIGHT}
    for start, options in PAGES:
        argv = ["python3", "-m", "mail_stop", "demo", "--stage", *options]
        command = shlex.join(argv)
        output = subprocess.check_output(argv, cwd=ROOT, env=env, text=True)
        lines = output.splitlines()
        if max(map(len, ["$ " + command, *lines])) > WIDTH - 4 or len(lines) > HEIGHT - 4:
            raise ValueError("Resize the terminal before rendering. The demo no longer fits.")
        now = start
        chunk = CLEAR + color("$ ", GREEN) + command
        if start:
            changed = "--without-late" if "--without-late" in options else shlex.join(options)
            yield [now, "o", chunk.removesuffix(changed)]
            for i in range(0, len(changed), 2):
                now += 0.07
                yield [now, "o", color(changed[i:i + 2], GOLD)]
            now += 0.5
            chunk = ""
        chunk += "\r\n"
        reveal = r"  X\d |RESULT" if start else r"  (XFINITY|VALPAK)|DAY 50|NEXT"
        for line in lines:
            if re.match(reveal, line):
                yield [now, "o", chunk]
                now += 1.5 if not start or line.startswith("RESULT") else 0.85
                chunk = ""
            chunk += "\r\n  " + highlight(line)
        yield [now, "o", chunk]


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--mp4", type=Path)
    args = parser.parse_args()
    if args.mp4 and args.mp4.suffix.lower() != ".mp4":
        parser.error("--mp4 requires an .mp4 file")
    with tempfile.TemporaryDirectory(prefix="mail-stop-record-") as tmp:
        cast = Path(tmp) / "demo.cast"
        cast.write_text("".join(json.dumps(event) + "\n" for event in record(Path(tmp))), encoding="utf-8")
        subprocess.run([
            "agg", "--quiet", "--theme", "github-dark", "--font-family", "Menlo,DejaVu Sans Mono,Liberation Mono",
            "--font-size", "24", "--line-height", "1.28", "--idle-time-limit", "20",
            "--last-frame-duration", "7", str(cast), str(GIF),
        ], check=True)
        if args.mp4:
            subprocess.run([
                "ffmpeg", "-v", "error", "-y", "-ignore_loop", "1",
                "-i", str(GIF), "-vf", "fps=25,pad=ceil(iw/2)*2:ceil(ih/2)*2", "-c:v", "libx264",
                "-crf", "15", "-pix_fmt", "yuv420p", "-movflags", "+faststart", str(args.mp4),
            ], check=True)


if __name__ == "__main__":
    main()
