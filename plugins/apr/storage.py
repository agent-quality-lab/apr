"""One local plugin history per configured data directory."""
import os
from pathlib import Path

from apr_core.review_store import DATABASE, ReviewStore, resolve_data_dir
from settings import preferences


def data_directory():
    inline = os.environ.get("APR_INLINE_HOME")
    if inline:
        base = Path(inline).expanduser()
        if not base.is_absolute() or base.is_symlink():
            raise ValueError("Invalid APR home")
        return base / "standalone"
    if not os.environ.get("APR_DATA_DIR"):
        configured = preferences().get("data_dir")
        if configured:
            directory = Path(configured)
            if not directory.is_absolute() or not (directory / DATABASE).is_file():
                raise ValueError("Configured APR history unavailable")
            return directory
    return resolve_data_dir()


def open_standalone():
    return ReviewStore.open(data_directory(), init_lock_timeout=5).tasks
