"""Paper-faithful turning-point primitives from El-Yaniv & Faynburd.

Reference: "Autoregressive short-term prediction of turning points using
support vector regression", arXiv:1209.0127 (Section 3 and Appendix A).

Three turning-point (pivot) definitions from Section 3.1:
  * degree   - a pivot of degree K is the extreme of the K bars on each side
  * momentum - swing of at least gamma within a lookahead window w
  * impact   - move of at least gamma after the pivot before it is crossed
plus the two-phase alternating-pivot extraction of Appendix A and the TP
oscillator of Definition 4.

A pivot is only *settled* once the data it was determined from has been seen
(the ``settled_at`` field). The oscillator is a hindsight target: it is only
ever used to build training labels, never as a feature.
"""
from dataclasses import dataclass

import numpy as np
from numpy.lib.stride_tricks import sliding_window_view


@dataclass
class Pivots:
    times: np.ndarray        # bar index of each pivot
    values: np.ndarray       # price at the pivot
    types: np.ndarray        # 1 = peak, 0 = trough
    settled_at: np.ndarray   # last bar index needed to determine the pivot

    def __len__(self):
        return len(self.times)

    def subset(self, mask):
        mask = np.asarray(mask, dtype=bool)
        return Pivots(self.times[mask], self.values[mask], self.types[mask],
                      self.settled_at[mask])


def _empty():
    return Pivots(np.empty(0, int), np.empty(0), np.empty(0, int), np.empty(0, int))


def _from_masks(close, peak, trough, settled):
    times = np.flatnonzero(peak | trough)
    types = peak[times].astype(int)
    return Pivots(times, close[times], types, settled[times])


def pivots_degree(close, k):
    """Pivots of degree K: strict extreme of the K bars on each side (Def. 1)."""
    close = np.asarray(close, dtype=float)
    n = len(close)
    peak = np.zeros(n, bool)
    trough = np.zeros(n, bool)
    if n > 2 * k:
        win = sliding_window_view(close, 2 * k + 1)
        center = win[:, k]
        peak[k:n - k] = (center > win[:, :k].max(1)) & (center > win[:, k + 1:].max(1))
        trough[k:n - k] = (center < win[:, :k].min(1)) & (center < win[:, k + 1:].min(1))
    return _from_masks(close, peak, trough, np.arange(n) + k)


def pivots_momentum(close, gamma, w):
    """Momentum pivots: swing of at least gamma inside a lookahead window w (Def. 3)."""
    close = np.asarray(close, dtype=float)
    n = len(close)
    if n <= w:
        return _empty()
    peak = np.zeros(n, bool)
    trough = np.zeros(n, bool)
    win = sliding_window_view(close, w + 1)          # rows cover [t, t + w]
    fwd_max = win[:, 1:].max(1)
    fwd_min = win[:, 1:].min(1)
    base = close[:n - w]
    trough[:n - w] = fwd_max / base >= 1 + gamma
    peak[:n - w] = base / fwd_min >= 1 + gamma
    return _from_masks(close, peak, trough, np.arange(n) + w)


def _next_extreme(close, smaller):
    """Index of the first later bar below (smaller=True) or above each bar, else n."""
    n = len(close)
    nxt = np.full(n, n, dtype=int)
    stack = []
    for i in range(n):
        while stack and (close[i] < close[stack[-1]] if smaller
                         else close[i] > close[stack[-1]]):
            nxt[stack.pop()] = i
        stack.append(i)
    return nxt


def _sparse(a, fn):
    """Sparse table for range queries (fn = np.maximum or np.minimum)."""
    levels = [a]
    j = 1
    while (1 << j) <= len(a):
        prev = levels[-1]
        step = 1 << (j - 1)
        levels.append(fn(prev[: len(a) - (1 << j) + 1], prev[step: len(a) - step + 1]))
        j += 1
    return levels


def _range(levels, l, r, fn=np.maximum):
    """Range query over inclusive [l, r] for arrays of endpoints (fn picks min or max)."""
    out = np.empty(len(l))
    j = np.floor(np.log2(r - l + 1)).astype(int)
    for jj in np.unique(j):
        m = j == jj
        out[m] = fn(levels[jj][l[m]], levels[jj][r[m] - (1 << jj) + 1])
    return out


def pivots_impact(close, gamma):
    """Impact pivots: move of at least gamma after the pivot before it is crossed (Def. 2)."""
    close = np.asarray(close, dtype=float)
    n = len(close)
    if n < 3:
        return _empty()
    nxt_lo = _next_extreme(close, smaller=True)
    nxt_hi = _next_extreme(close, smaller=False)
    mx = _sparse(close, np.maximum)
    mn = _sparse(close, np.minimum)
    idx = np.arange(n)
    up = _range(mx, idx, np.minimum(nxt_lo, n - 1)) / close      # max after / price
    down = close / _range(mn, idx, np.minimum(nxt_hi, n - 1), np.minimum)  # price / min after
    trough = up >= 1 + gamma
    peak = down >= 1 + gamma
    both = trough & peak  # a bar can qualify both ways; keep the stronger swing
    peak[both & (up >= down)] = False
    trough[both & (up < down)] = False
    settled = np.where(trough, nxt_lo, nxt_hi)
    return _from_masks(close, peak, trough, settled)


PIVOT_FUNCTIONS = {"degree": pivots_degree, "momentum": pivots_momentum,
                  "impact": pivots_impact}


def pivot_args(kind, args):
    """Extra parameters for each pivot type from a CLI namespace."""
    if kind == "degree":
        return {"k": args.k}
    if kind == "momentum":
        return {"gamma": args.gamma, "w": args.lookahead}
    return {"gamma": args.gamma}


def confirmation_horizon(kind, extra):
    """Bars after a pivot by which no *new pivot time* can appear before it."""
    if kind == "degree":
        return extra["k"]
    if kind == "momentum":
        return extra["w"]
    return None  # impact crossings are unbounded in time


def alternating(pivots):
    """Alternating peak/trough sequence, Appendix A.

    Phase 1 keeps the first pivot and then every pivot of the opposite type,
    discarding the rest. Phase 2 replaces each kept pivot with a more extreme
    discarded pivot of the same type lying between its two same-type neighbours.
    """
    order = np.argsort(pivots.times, kind="stable")
    times, values, types = pivots.times[order], pivots.values[order], pivots.types[order]
    settled = pivots.settled_at[order]

    kept, discarded = [], []
    for i in range(len(times)):
        if kept and types[i] == types[kept[-1]]:
            discarded.append(i)
        else:
            kept.append(i)

    discarded = np.asarray(discarded, dtype=int)
    if len(kept) > 2 and len(discarded):
        for typ, better in ((1, np.greater), (0, np.less)):
            cand = discarded[types[discarded] == typ]
            cand = cand[np.argsort(times[cand], kind="stable")]
            ctimes, cvalues = times[cand], values[cand]
            for j in range(1, len(kept) - 1):
                if types[kept[j]] != typ or len(cand) == 0:
                    continue
                lo = np.searchsorted(ctimes, times[kept[j - 1]], side="right")
                hi = np.searchsorted(ctimes, times[kept[j + 1]], side="left")
                if hi <= lo:
                    continue
                seg = cvalues[lo:hi]
                best = lo + (np.argmax(seg) if typ == 1 else np.argmin(seg))
                if better(cvalues[best], values[kept[j]]):
                    kept[j] = cand[best]

    kept = np.asarray(kept, dtype=int)
    return Pivots(times[kept], values[kept], types[kept], settled[kept])


def tp_oscillator(close, pivots):
    """TP oscillator (Definition 4): 0 at troughs, 1 at peaks, linear between.

    Past the last pivot the paper leaves the oscillator undefined (its first/
    last-element exception). We extend it through the open swing with a
    provisional pivot at the running extreme since the last pivot - causal and
    keeps labels usable near a segment's end. Before the first pivot it
    stays NaN.
    """
    close = np.asarray(close, dtype=float)
    n = len(close)
    gamma = np.full(n, np.nan)
    times, values, types = pivots.times, pivots.values, pivots.types
    if len(times) == 0:
        return gamma
    if len(times) >= 2:
        pos = np.searchsorted(times, np.arange(n), side="right") - 1
        inside = (pos >= 0) & (pos + 1 < len(times))
        p = pos[inside]
        q = p + 1
        trough = np.where(types[p] == 0, values[p], values[q])
        peak = np.where(types[p] == 0, values[q], values[p])
        denom = peak - trough
        good = denom > 0
        vals = np.full(len(p), np.nan)
        vals[good] = np.clip((close[inside][good] - trough[good]) / denom[good], 0.0, 1.0)
        gamma[inside] = vals
    gamma[times[types == 0]] = 0.0
    gamma[times[types == 1]] = 1.0

    # open last swing: provisional pivot at the running extreme since the last pivot
    last = times[-1]
    tail = close[last:]
    if len(tail) > 1:
        if types[-1] == 0:  # waiting for a peak
            prov = np.maximum.accumulate(tail)
            denom = prov - values[-1]
            gamma[last:] = np.where(denom > 0,
                                   np.clip((tail - values[-1]) / np.where(denom > 0, denom, 1), 0, 1),
                                   0.0)
        else:              # waiting for a trough: 0 at the provisional low, 1 at the peak
            prov = np.minimum.accumulate(tail)
            denom = values[-1] - prov
            gamma[last:] = np.where(
                denom > 0,
                np.clip((tail - prov) / np.where(denom > 0, denom, 1), 0, 1),
                1.0)
        gamma[last] = 0.0 if types[-1] == 0 else 1.0
    return gamma
