"""Run as `python3 -m cc_checks`, for example with sudo from a checkout, without installing."""

import sys

from .cli import main

sys.exit(main())
