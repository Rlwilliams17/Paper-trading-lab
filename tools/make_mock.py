"""Generate a MOCK Yahoo-format 5m fixture (clearly labeled, never real market data).

Three sessions with premarket bars. Session 3 contains a planted X2 sequence above the
prior-day high and an ORB close above the range, so the demo shows both paths.
  python tools/make_mock.py > fixtures/MOCK_SPY_5m.json
"""
import json
import random
import sys
from datetime import date, datetime, time, timedelta

sys.path.insert(0, '.')
from itl.bars import ET  # noqa: E402

random.seed(7)
DAYS = [date(2026, 11, 16), date(2026, 11, 17), date(2026, 11, 18), date(2026, 11, 19), date(2026, 11, 20), date(2026, 11, 23), date(2026, 11, 24)]


def walk(p, n, drift=0.0, vol=0.12, base_v=40000):
    out = []
    for _ in range(n):
        o = p
        c = o + random.gauss(drift, vol)
        h, l = max(o, c) + abs(random.gauss(0, vol / 2)), min(o, c) - abs(random.gauss(0, vol / 2))
        out.append([round(o, 2), round(h, 2), round(l, 2), round(c, 2), int(base_v * random.uniform(0.6, 1.4))])
        p = c
    return out, p


def main():
    ts, rows, p = [], [], 600.0
    for i, d in enumerate(DAYS):
        pm, p = walk(p, 24, 0.0, 0.05, 3000)  # 7:30-9:30 premarket
        t0 = datetime.combine(d, time(7, 30), ET)
        if i < len(DAYS) - 1:
            rth, p = walk(p, 78, (0.03 if i < 2 else -0.025))
        else:
            prior_high = max(r[1] for r in rows_by_day[-1])
            # opening range, then push to prior high, base above it, second break with volume
            rth, p = walk(p, 3, 0.0, 0.10)
            seq = []
            ref = prior_high
            seq.append([round(p, 2), round(ref + 0.15, 2), round(p - 0.05, 2), round(ref - 0.05, 2), 52000])  # first wick
            seq.append([round(ref - 0.05, 2), round(ref + 0.30, 2), round(ref + 0.01, 2), round(ref + 0.22, 2), 38000])
            seq.append([round(ref + 0.22, 2), round(ref + 0.33, 2), round(ref + 0.05, 2), round(ref + 0.12, 2), 30000])
            seq.append([round(ref + 0.12, 2), round(ref + 0.80, 2), round(ref + 0.10, 2), round(ref + 0.75, 2), 61000])  # X2
            rth += seq
            p = ref + 0.75
            more, p = walk(p, 71, 0.03)
            rth += more
        day_rows = pm + rth
        for j, r in enumerate(day_rows):
            ts.append(int((t0 + timedelta(minutes=5 * j)).timestamp()))
        rows += day_rows
        rows_by_day.append(rth)
    q = dict(open=[r[0] for r in rows], high=[r[1] for r in rows], low=[r[2] for r in rows], close=[r[3] for r in rows],
             volume=[r[4] for r in rows])
    json.dump(dict(_MOCK='synthetic data for demo and tests only', chart=dict(result=[dict(timestamp=ts, indicators=dict(quote=[q]))])),
              sys.stdout)


rows_by_day = []
if __name__ == '__main__':
    main()
