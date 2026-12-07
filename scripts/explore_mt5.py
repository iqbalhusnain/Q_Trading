import MetaTrader5 as mt5
import pandas as pd

if not mt5.initialize(): 
    raise SystemExit(mt5.last_error())
mt5.symbol_select("EURUSD", True)
rates=mt5.copy_rates_from_pos("EURUSD", mt5.TIMEFRAME_M15, 0, 3)
if rates is None:
    raise SystemExit(mt5.last_error())

mt5.shutdown()

df = pd.DataFrame(rates)
df["time"] = pd.to_datetime(df["time"], unit="s")
print(df)
print(df.dtypes)