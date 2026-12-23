"""Rolling-origin backtest: every forecast is scored on 14 days the model never saw while fitting.
Run:  python backtest.py      (prints a table and writes backtest_results.json / backtest_results.md)"""
import json, time, numpy as np
from datetime import date, timedelta
from database import init_db, get_db
from forecasting import _daily, _ma, _wd, _ls, _ml, _metrics, HOLD
METHODS = {'Moving Average (7-day)': _ma, 'Weekday Average (4 wk)': _wd, 'Level x Season baseline': _ls, 'ML Regression (Ridge)': _ml}

def synthetic(seed, n=240):
    """Unseen test series: random sales rate, weekday pattern, trend and noise (different from the app's seed data)."""
    r = np.random.default_rng(seed); rate = r.uniform(.6, 4); prof = r.uniform(.5, 1.5, 7); prof /= prof.mean()
    tr = r.uniform(-.002, .004); nz = r.uniform(.25, .45); days = [date.today() - timedelta(days=n - i) for i in range(n)]
    mu = np.array([rate * prof[d.weekday()] * (1 + tr * i) for i, d in enumerate(days)])
    y = np.maximum(0, np.trunc(r.normal(mu, nz * rate)))
    best = np.maximum(0, np.trunc(r.normal(mu, nz * rate, size=(2000, n)))).mean(0)      # the true expected sales
    return days, y, best

def evaluate(series, origins):
    res = {m: [] for m in METHODS}; orc = []
    for days, y, best in series:
        for k in origins:
            cut = len(y) - k * HOLD
            if cut < 36: continue
            for m, fn in METHODS.items():
                t = time.perf_counter(); f = fn(y[:cut], days[:cut], HOLD)
                res[m].append({**_metrics(y[cut:cut + HOLD], f), 'ms': (time.perf_counter() - t) * 1000})
            if best is not None: orc.append(_metrics(y[cut:cut + HOLD], best[cut:cut + HOLD]))
    out = {m: {k: round(float(np.mean([r[k] for r in v])), 3) for k in v[0]} | {'windows': len(v)} for m, v in res.items()}
    if orc: out['Best possible (true expected sales)'] = {k: round(float(np.mean([r[k] for r in orc])), 3) for k in orc[0]} | {'windows': len(orc)}
    return out

init_db(); db = get_db(); seed = []
for p in db.execute('SELECT id FROM products').fetchall():
    d, y = _daily(db.execute('SELECT units_sold, sale_date FROM sales_history WHERE product_id=? ORDER BY sale_date', (p['id'],)).fetchall()); seed.append((d, y, None))
sets = {'App seed data (10 products, 90 days)': evaluate(seed, (3, 2, 1)),
        'Unseen synthetic data (20 series, 240 days, different weekday patterns)': evaluate([synthetic(5000 + s) for s in range(20)], (4, 3, 2, 1))}
json.dump(sets, open('backtest_results.json', 'w'), indent=1); md = '# Backtest results (every forecast scored on 14 unseen days)\n'
for title, r in sets.items():
    print(f'\n{title}'); print(f"{'':38}{'MAE':>6}{'RMSE':>7}{'14-day total acc %':>20}{'ms':>7}{'windows':>9}")
    md += f'\n## {title}\n\n| Method | MAE | RMSE | 14-day total accuracy % | ms/call | windows |\n|---|---|---|---|---|---|\n'
    for m, v in r.items():
        print(f"{m:38}{v['mae']:6.3f}{v['rmse']:7.3f}{v['accuracy']:20.1f}{v.get('ms', 0):7.1f}{v['windows']:9d}")
        md += f"| {m} | {v['mae']} | {v['rmse']} | {v['accuracy']} | {v.get('ms', '')} | {v['windows']} |\n"
open('backtest_results.md', 'w', encoding='utf-8').write(md)
