"""Compatibility import for the legacy APR service and scripts."""
import sys
from plugins.apr.apr_core import task_store as _implementation

sys.modules[__name__] = _implementation
