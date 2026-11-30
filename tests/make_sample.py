"""Kept for the tests and old instructions: the sample project now lives in the package.

    python tests/make_sample.py /tmp/sample
"""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from myelint.sample import OWNER, PEOPLE, STORY, commit, main, run  # noqa: E402

__all__ = ["OWNER", "PEOPLE", "STORY", "commit", "main", "run"]

if __name__ == "__main__":
    print(main(sys.argv[1] if len(sys.argv) > 1 else "/tmp/myelint-sample"))
