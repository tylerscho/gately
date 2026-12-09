"""Entry point used by bin/gately. Runs under `python3 -I -B`, so it adds only its own folder to the import path."""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
sys.dont_write_bytecode = True

from gately.cli import main  # noqa: E402

sys.exit(main())
