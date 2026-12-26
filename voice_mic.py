#!/usr/bin/env python3
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

import common

_lock = common.acquire_single_instance()
if _lock is None:
    sys.exit(0)

if sys.platform == 'win32':
    from overlay_windows import main
else:
    from overlay_linux import main


if __name__ == '__main__':
    main()
