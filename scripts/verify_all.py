"""Run Rebook's keyless checks, then independently verify the saved receipts."""

import argparse
import subprocess
import sys
from pathlib import Path

from rebook.__main__ import verify_proof
from scripts.inbox_proof import verify_recording


def main():
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("--trap-zip", type=Path, help="also rerun the four official Inbox & Calendar files")
    args = cli.parse_args()
    checks = [
        ["unittest", "discover", "-s", "tests", "-v"],
        ["tests.workload"],
        ["rebook", "--profile", "examples/design-review.json", "challenge", "examples/design-review.eml"],
        ["scripts.inbox_proof"],
    ]
    if args.trap_zip:
        checks.append(["tests.trap_pack", str(args.trap_zip)])
    for check in checks:
        print("\nRunning: python -m " + " ".join(check), flush=True)
        result = subprocess.run([sys.executable, "-m", *check])
        if result.returncode:
            return result.returncode
    proofs = sorted({*Path("traces").rglob("receipt.json"), *Path("tests/trap-pack").rglob("receipt.json")})
    if not proofs:
        raise ValueError("No recorded proofs found; run from the Rebook source folder")
    for proof in proofs:
        if not verify_proof(proof.parent):
            raise ValueError(f"Failed offline verification: {proof.parent}")
    print("Recorded inbox: " + verify_recording(Path("traces/inbox-proof")))
    print(f"verify_all: PASS ({len(proofs)} recorded receipts verified offline)")
    return 0


if __name__ == "__main__":
    sys.exit(main())
