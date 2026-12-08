from __future__ import annotations

from . import culture, dataset, discovery, evaluation, quotes, replay, report, sample, weather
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
        print(replay.run())
    elif step == 'replay-status':
        print(replay.status())
    elif step == 'report':
        print(report.build())
    else:
        print('unknown step')
        return 2
    return 0
