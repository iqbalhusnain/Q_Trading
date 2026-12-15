"""Independent cash-flow reference accounting (does not import the engine).

Consumes an execution ledger (signed quantity, price, commission) and keeps
plain cash, quantity and average cost. Equity marks longs at bid, shorts at ask.

Reconciliation identity with the margined production account:
    cash_production = cash_reference + quantity * average_entry
    equity_production = equity_reference
"""
import numpy as np


class ReferenceAccount:
    def __init__(self, capital):
        self.cash = float(capital)
        self.qty = 0.0
        self.avg = 0.0
        self.realized = 0.0
        self.fees = 0.0

    def apply(self, signed_qty, price, commission=0.0):
        self.cash -= signed_qty * price + commission
        self.fees += commission
        prev = self.qty
        new = prev + signed_qty
        if prev != 0 and (prev > 0) != (new > 0):
            closing = min(abs(prev), abs(signed_qty))
            self.realized += closing * (price - self.avg) * np.sign(prev)
        elif prev != 0 and abs(new) < abs(prev):
            self.realized += abs(signed_qty) * (price - self.avg) * np.sign(prev)
        if new == 0:
            self.avg = 0.0
        elif prev == 0 or (prev > 0) != (new > 0):
            self.avg = price
        elif abs(new) > abs(prev):
            self.avg = (self.avg * abs(prev) + price * abs(signed_qty)) / abs(new)
        self.qty = new

    def equity(self, bid, ask):
        mark = bid if self.qty >= 0 else ask
        return self.cash + self.qty * mark
