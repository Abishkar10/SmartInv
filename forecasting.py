"""SmartInv forecasting: Moving Average baseline and a Ridge Regression model that learns corrections to a
seasonal baseline (recent level x the usual pattern for that weekday). Direct multi-horizon, non-recursive.
Reported metrics come from a TRUE hold-out: the last 14 days are removed before fitting."""
import time
import numpy as np
from datetime import datetime, timedelta, date
from sklearn.linear_model import Ridge
from sklearn.preprocessing import StandardScaler

HOLD = 14
SEAS_WIN, SEAS_SHRINK = 84, 2.0   # days used for the weekday pattern; shrinkage towards 'no weekday effect'
FEATS = (0, 1, 0, 1)              # corrections used: (recent level, smoothed level, long-run level, trend)
ALPHAS = (1.0, 10.0, 100.0, 1000.0, 1e6)   # candidate Ridge penalties (1e6 = keep the baseline)

def _daily(rows):
    """Sum sales per calendar day and fill missing days with 0 -> (dates, values)."""
    agg = {}
    for r in rows:
        try: u, d = r['units_sold'], r['sale_date']
        except (TypeError, KeyError, IndexError): u, d = r[0], r[1]
        d = datetime.strptime(str(d)[:10], '%Y-%m-%d').date()
        agg[d] = agg.get(d, 0.0) + float(u)
    yday = date.today() - timedelta(days=1)
    if not agg: return [yday], np.array([1.0])
    start, end = min(agg), max(max(agg), yday)
    days = [start + timedelta(days=i) for i in range((end - start).days + 1)]
    return days, np.array([agg.get(d, 0.0) for d in days])

def _ma(y, days, h, window=7):
    return np.full(h, y[-window:].mean())

def _wd(y, days, h):
    """Seasonal baseline: mean of the same weekday over the last 4 weeks."""
    L = len(y)
    return np.array([y[[L + k - 7 * j for j in range(1, 10) if 0 <= L + k - 7 * j < L][:4]].mean() for k in range(h)])

def _prep(y, wk):
    """Rolling features for every origin day T, computed from data up to T only (no leakage)."""
    n = len(y); idx = np.arange(n); cs = np.r_[0, np.cumsum(y)]
    def avg(a):
        lo = np.maximum(0, idx - a + 1); return (cs[idx + 1] - cs[lo]) / (idx + 1 - lo)
    L7, L28, MW = avg(7), avg(28), avg(SEAS_WIN)                    # recent, medium and long-run level
    E = np.zeros(n); E[0] = y[0]; w = 1 - 0.5 ** (1 / 10)           # exponentially weighted level (half-life 10 days)
    for t in range(1, n): E[t] = w * y[t] + (1 - w) * E[t - 1]
    lo, hi = np.maximum(0, idx - 55), np.maximum(0, idx - 27)
    prev = np.where(idx >= 55, (cs[hi] - cs[lo]) / np.maximum(hi - lo, 1), L28)
    loW = np.maximum(0, idx - SEAS_WIN + 1); SI = np.ones((7, n))
    for d in range(7):                                              # weekday index = weekday mean / overall mean, shrunk towards 1
        m = (wk == d); cd = np.r_[0, np.cumsum(y * m)]; cn = np.r_[0, np.cumsum(m)]
        SI[d] = np.where(MW > 0, ((cd[idx + 1] - cd[loW] + SEAS_SHRINK * MW) / (cn[idx + 1] - cn[loW] + SEAS_SHRINK)) / np.where(MW > 0, MW, 1), 1.0)
    return {'L7': L7, 'L28': L28, 'MW': MW, 'E': E, 'slope': (L28 - prev) / 28, 'SI': SI}

def _bf(P, wk, T, k):
    """Baseline (level x weekday index) and the correction features for predicting day T+k from origin T."""
    si = P['SI'][(wk[T] + k) % 7, T]; L = P['L28'][T]
    F = np.column_stack([si * (P['L7'][T] - L), si * (P['E'][T] - L), si * (P['MW'][T] - L), si * P['slope'][T] * (k + 14)])
    return si * L, F[:, [i for i, f in enumerate(FEATS) if f]]

def _pairs(last):                                                   # (origin, horizon) pairs whose target day <= last
    T = np.array([t for t in range(27, last) for _ in range(min(30, last - t))])
    k = np.array([j for t in range(27, last) for j in range(1, min(30, last - t) + 1)])
    return T, k

def _fit(P, wk, y, last, alpha):
    """Ridge learns CORRECTIONS to the baseline; a large penalty means 'trust the baseline'."""
    T, k = _pairs(last); b, F = _bf(P, wk, T, k)
    return Ridge(alpha=alpha, fit_intercept=False).fit(F, y[T + k] - b)

def _predict(P, wk, m, T, k):
    b, F = _bf(P, wk, T, k); return np.maximum(0, b + m.predict(F))

def _pick_alpha(P, wk, y):
    """Choose the penalty on two recent 14-day validation windows that are never used for fitting."""
    n = len(y)
    if n < 70: return ALPHAS[2]
    errs = [sum(np.mean(np.abs(y[c:c + 14] - _predict(P, wk, _fit(P, wk, y, c - 1, a), np.full(14, c - 1), np.arange(1, 15)))) for c in (n - 14, n - 28)) for a in ALPHAS]
    return ALPHAS[int(np.argmin(errs))]

def _ml(y, days, h):
    wk = np.array([d.weekday() for d in days]); P = _prep(y, wk); n = len(y)
    return _predict(P, wk, _fit(P, wk, y, n - 1, _pick_alpha(P, wk, y)), np.full(h, n - 1), np.arange(1, h + 1))

def _metrics(a, p):
    mae = float(np.mean(np.abs(a - p))); rmse = float(np.sqrt(np.mean((a - p) ** 2)))
    return {'mae': round(mae, 2), 'rmse': round(rmse, 2),
            'daily_accuracy': round(max(0.0, 100 - mae / max(a.mean(), 0.01) * 100), 1),
            'accuracy': round(max(0.0, 100 - abs(a.sum() - p.sum()) / max(a.sum(), 0.01) * 100), 1)}  # 14-day total

def _pack(name, fn, days, y, horizon, t0):
    m = _metrics(y[-HOLD:], fn(y[:-HOLD], days[:-HOLD], HOLD))     # fitted WITHOUT the last 14 days
    f = fn(y, days, horizon)
    return {'method': name, 'daily_avg': round(float(f.mean()), 2), 'forecast': [round(float(v), 2) for v in f],
            'dates': [(days[-1] + timedelta(days=i + 1)).isoformat() for i in range(horizon)],
            'metrics': {**m, 'speed_ms': round((time.perf_counter() - t0) * 1000, 1)}}

def moving_average_forecast(sales_rows, window=7, horizon=30):
    t0 = time.perf_counter(); days, y = _daily(sales_rows)
    pad = HOLD + window - len(y)
    if pad > 0:
        days = [days[0] - timedelta(days=pad - i) for i in range(pad)] + days; y = np.r_[np.full(pad, y.mean()), y]
    return _pack('Moving Average', lambda a, d, h: _ma(a, d, h, window), days, y, horizon, t0)

def ml_forecast(sales_rows, horizon=30):
    t0 = time.perf_counter(); days, y = _daily(sales_rows)
    if len(y) < 50: return moving_average_forecast(sales_rows, horizon=horizon)   # too little history for ML
    return _pack('ML Regression', _ml, days, y, horizon, t0)

def reorder_suggestion(in_stock, forecast_result):
    daily = forecast_result['daily_avg']
    if daily <= 0: return {'days_until_stockout': 999, 'suggested_qty': 0, 'daily_avg': 0.0}
    return {'days_until_stockout': int(in_stock / daily), 'suggested_qty': int(daily * 30 + daily * 7), 'daily_avg': round(daily, 2)}

def _ls(y, days, h):
    """Level x Season baseline (no learning): 28-day level times the shrunk weekday index. Used for benchmarking."""
    wk = np.array([d.weekday() for d in days]); P = _prep(y, wk); n = len(y)
    return P['SI'][(wk[np.full(h, n - 1)] + np.arange(1, h + 1)) % 7, n - 1] * P['L28'][n - 1]
