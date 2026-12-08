from __future__ import annotations

import json

from . import (binding, chain_check, culture, dataset, discovery, evaluation, preflight, quotes, readiness_report, replay, replay_status, report,
               sample, weather)
from .client import Vike


def main(argv) -> int:
    step = argv[0] if argv else 'help'
    if step == 'discover-weather':
        discovery.weather(Vike('campaign'), cities=int(argv[1]) if len(argv) > 1 else 20)
    elif step == 'sample-weather':
        print(sample.weather()[1])
    elif step == 'quotes-weather':
        print(quotes.acquire(sample.weather()[0], Vike('campaign'), 'weather'))
    elif step == 'weather-data':
        rows = sample.weather()[0]
        for station, unit in sorted(set(zip(rows['station'], rows['unit']))):
            observed, forecast = weather.station_data(station, unit)
            print(f'{station}: {len(observed)} observed days, {len(forecast)} forecast days')
    elif step == 'coverage-weather':
        frame, why = dataset.build(sample.weather()[0])
        print(why)
        print(dataset.coverage(frame))
    elif step == 'discover-culture':
        culture.discover(Vike('campaign'))
    elif step == 'metadata-culture':
        print(culture.fetch_metadata(Vike('campaign'), int(argv[1])))
    elif step == 'sample-culture':
        print(culture.sample()[1])
    elif step == 'quotes-culture':
        print(quotes.acquire(culture.sample()[0], Vike('campaign'), 'culture'))
    elif step == 'freeze':
        print(evaluation.freeze())
    elif step == 'settle':
        evaluation.settle()
    elif step == 'verify-onchain':
        print(evaluation.verify_onchain())
    elif step == 'evaluate':
        print(evaluation.run()['primary'])
    elif step == 'replay':
        try:
            out = replay.run()
        except (preflight.Blocked, binding.Incompatible) as exc:
            print(f'REPLAY BLOCKED, nothing was requested: {exc}')
            return 1
        print(open(out['report']).read())
        print(json.dumps({k: v for k, v in out.items() if k != 'report'}, indent=1, default=str))
        return 1 if out.get('errors') else 0
    elif step == 'replay-status':
        print(replay_status.render(replay.status(), {}))
    elif step == 'preflight':
        try:
            out = preflight.run()
        except binding.Incompatible as exc:
            print(f'PREFLIGHT BLOCKED, nothing was requested: {exc}')
            return 1
        print(json.dumps(out, indent=1))
        return 0 if out['passed'] else 1
    elif step == 'chain-check':
        print(json.dumps(chain_check.run(), indent=1))
    elif step == 'readiness-report':
        print(readiness_report.build())
    elif step == 'report':
        print(report.build())
    else:
        print('unknown step')
        return 2
    return 0
