import math


def blend_probs(raw, market, alpha):
    p = [(1.0 - alpha) * b + alpha * a for a, b in zip(raw, market)]
    total = sum(p)
    return [x / total for x in p] if total > 0 else list(market)


def handicap_probs(matrix, line):
    out = [0.0, 0.0, 0.0]
    for (home_goals, away_goals), p in matrix.items():
        diff = home_goals + line - away_goals
        out[0 if diff > 0 else 1 if diff == 0 else 2] += p
    total = sum(out)
    return [x / total for x in out] if total > 0 else out


def handicap_result(score, line):
    home_goals, away_goals = (int(x) for x in score.split(":", 1))
    diff = home_goals + line - away_goals
    return 0 if diff > 0 else 1 if diff == 0 else 2


class MarketCalibrator:
    def __init__(self, min_samples=50, window=220, max_alpha=0.5):
        self.min_samples = min_samples
        self.window = window
        self.max_alpha = max_alpha
        self.rows = {"spf": [], "hc": []}

    def add(self, market, raw, market_probs, result):
        if len(raw) == 3 and len(market_probs) == 3 and result in (0, 1, 2):
            rows = self.rows[market]
            rows.append((list(raw), list(market_probs), result))
            del rows[:-self.window]

    def alpha(self, market):
        rows = self.rows[market][-self.window:]
        if len(rows) < self.min_samples:
            return 0.0

        def loss(alpha):
            total = 0.0
            for raw, market_probs, result in rows:
                p = blend_probs(raw, market_probs, alpha)[result]
                total -= math.log(max(p, 1e-9))
            return total / len(rows)

        candidates = [i * 0.05 for i in range(int(self.max_alpha / 0.05) + 1)]
        return min(candidates, key=loss)

    def calibrate(self, market, raw, market_probs):
        return blend_probs(raw, market_probs, self.alpha(market))
