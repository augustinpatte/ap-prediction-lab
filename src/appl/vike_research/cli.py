from __future__ import annotations

from . import discovery
from .client import Vike


def main(argv) -> int:
    step = argv[0] if argv else 'help'
    if step == 'discover-weather':
        discovery.weather(Vike('campaign'), cities=int(argv[1]) if len(argv) > 1 else 20)
    else:
        print('unknown step')
        return 2
    return 0
