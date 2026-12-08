"""Entry point: python -m solar_monitor"""

import sys

from solar_monitor.cli import main as cli_main
from solar_monitor.monitor import main as monitor_main

if __name__ == "__main__":
    if len(sys.argv) > 1:
        raise SystemExit(cli_main())
    raise SystemExit(monitor_main() or 0)
