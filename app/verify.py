"""One-command local or CI verification using disposable test schemas."""

import argparse
import json
import subprocess
import sys
from pathlib import Path


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--out", type=Path, required=True)
    args = parser.parse_args()
    out = args.out
    if out.exists() and any(out.iterdir()):
        parser.error("Choose an empty verification directory")
    out.mkdir(parents=True, exist_ok=True)

    def run(*args):
        subprocess.run([sys.executable, *map(str, args)], check=True)

    run("-m", "ruff", "check", ".")
    run("-m", "ruff", "format", "--check", ".")
    run("-m", "pytest", "-q", "-ra", "--strict-markers")
    kit = Path("leadpilot-kit/checks")
    if (kit / "events.jsonl").exists() and (kit / "verify.py").exists():
        observed = out / "observed.jsonl"
        run(
            "-m", "app.scenarios", "--input", kit / "events.jsonl", "--output", observed
        )
        rows = [
            json.loads(line)
            for line in observed.read_text(encoding="utf8").splitlines()
        ]
        corrupted = out / "corrupted.jsonl"
        corrupted.write_text(
            "".join(json.dumps(row) + "\n" for row in rows[1:]), encoding="utf8"
        )
        if (
            subprocess.run(
                [sys.executable, str(kit / "verify.py"), str(corrupted)]
            ).returncode
            == 0
        ):
            raise RuntimeError("Checker accepted corrupted observations")
        run(kit / "verify.py", observed)
    else:
        print(
            "Private kit absent; public workflow regression and frozen benchmark gates apply.",
            flush=True,
        )
    run(
        "-m",
        "app.evaluate",
        "--mode",
        "offline",
        "--variants",
        "A",
        "B",
        "--split",
        "dev",
        "--out",
        out / "offline",
    )
    run("-m", "app.hardening", "--out", out / "reliability")


if __name__ == "__main__":
    main()
