"""Compatibility import for the legacy APR service and scripts."""
import sys
from plugins.apr.apr_core import codex_context as _implementation

if __name__ == "__main__":
    sys.exit(_implementation.main())

sys.modules[__name__] = _implementation
