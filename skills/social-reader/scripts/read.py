"""hermes-social-reader: read public posts, threads and reviews. One JSON envelope on stdout.

    python3 read.py <channel> <action> [arguments]     python3 read.py doctor [--reset]
"""

import sys
from pathlib import Path

sys.dont_write_bytecode = True  # nothing written into the plugin's folders
sys.path.insert(0, str(Path(__file__).resolve().parent))

from socialreader.gate import main  # noqa: E402

if __name__ == "__main__":
    sys.exit(main())
