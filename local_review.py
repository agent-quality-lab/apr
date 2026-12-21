"""Keep the original browser launcher command available from source."""
from pathlib import Path
import runpy

if __name__ == "__main__":
    runpy.run_path(str(Path(__file__).resolve().parent / "plugins/apr/local_review.py"),
                   run_name="__main__")
