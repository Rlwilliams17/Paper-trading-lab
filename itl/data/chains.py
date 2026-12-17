"""Option chain source: CBOE delayed quotes first, Alpaca's free indicative feed when CBOE
refuses (CBOE returns 403 to GitHub runners). After the first CBOE refusal in a run, CBOE is
skipped for the rest of that run. `used` records which feed actually served each ticker, so
labels show the real source."""
from itl.data.providers import Cboe


class ChainSource:
    def __init__(self, alpaca=None, cboe=None, exp_lte=None):
        self.cboe = cboe if cboe is not None else Cboe()
        self.alp = alpaca
        self.exp_lte = exp_lte
        self.cboe_blocked = False
        self.used = {}

    def fetch(self, t):
        if not self.cboe_blocked:
            try:
                out = self.cboe.chain(t)
                self.used[t] = out[1]['source']
                return out
            except Exception as e:
                if getattr(e, 'code', None) in (401, 403):
                    self.cboe_blocked = True
                if not (self.alp and self.alp.available):
                    raise
        if not (self.alp and self.alp.available):
            raise RuntimeError('CBOE blocked and no Alpaca keys for the fallback feed')
        out = self.alp.chain(t, exp_lte=self.exp_lte) if self.exp_lte else self.alp.chain(t)
        self.used[t] = out[1]['source']
        return out

    def label(self):
        srcs = sorted(set(self.used.values()))
        names = {'cboe_delayed': 'cboe_delayed (~15 min)', 'alpaca_indicative': 'alpaca_indicative (free, delayed, not OPRA)'}
        return ' + '.join(names.get(s, s) for s in srcs) or 'none (no chain loaded)'
