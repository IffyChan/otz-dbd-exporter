"""Compare Python CLI output with the userscript's Markdown (JS, via tools/parity_test.js).

Run:
    node tools/parity_test.js
    python tools/parity_check.py
Exit code 0 means every pair is byte-identical.
"""

from __future__ import annotations

import difflib
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
OUT = ROOT / ".test"
PY = sys.executable or "python"

CASES = [
    # (output filename, argv)
    ("js-universal-builds-compact.md", ["build", "universal", "--style", "compact"]),
    ("js-universal-builds-full.md", ["build", "universal", "--style", "full"]),
    ("js-the-trapper-compact.md", ["build", "trapper", "--style", "compact"]),
    ("js-the-trapper-full.md", ["build", "trapper", "--style", "full"]),
    ("js-solo-survivor-compact.md", ["build", "solo", "--side", "survivors"]),
    ("js-solo-survivor-full.md", ["build", "solo", "--side", "survivors", "--style", "full"]),
    ("js-bundle-killers-compact.md", ["bundle", "--side", "killers"]),
    ("js-perks-killers.md", ["perks", "--side", "killers"]),
    ("js-addons-trapper-compact.md", ["addons", "trapper"]),
    ("js-addons-trapper-full.md", ["addons", "trapper", "--style", "full"]),
    ("js-addons-all-compact.md", ["addons"]),
    ("js-characters-skull-compact.md", ["characters", "skull merchant"]),
    ("js-characters-skull-full.md", ["characters", "skull merchant", "--style", "full"]),
    ("js-characters-killers-compact.md", ["characters", "--side", "killers"]),
    ("js-characters-all-compact.md", ["characters"]),
]


def main() -> int:
    if not OUT.exists():
        raise SystemExit("run `node tools/parity_test.js` first")
    failures = 0
    for filename, argv in CASES:
        js_path = OUT / filename
        if not js_path.exists():
            print(f"MISSING {filename}")
            failures += 1
            continue
        result = subprocess.run(
            [PY, str(ROOT / "otz_export.py"), *argv],
            cwd=ROOT,
            check=False,
            capture_output=True,
            text=True,
            encoding="utf-8",
        )
        if result.returncode != 0:
            print(f"FAIL  {filename}: python exited {result.returncode}\n{result.stderr}")
            failures += 1
            continue
        py_text = result.stdout
        js_text = js_path.read_text(encoding="utf-8")
        if py_text == js_text:
            print(f"OK    {filename} ({len(py_text):,} bytes)")
            continue
        failures += 1
        print(f"DIFF  {filename}")
        diff = difflib.unified_diff(
            py_text.splitlines(True),
            js_text.splitlines(True),
            fromfile="python",
            tofile="userscript",
            n=1,
        )
        for line in list(diff)[:40]:
            print("   ", line.rstrip("\n"))
    print(f"\n{'ALL MATCH' if failures == 0 else f'{failures} failing case(s)'}")
    return 1 if failures else 0


if __name__ == "__main__":
    raise SystemExit(main())
