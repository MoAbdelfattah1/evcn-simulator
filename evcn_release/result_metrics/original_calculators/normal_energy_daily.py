"""Original daily-energy functions; their calculation bodies are unchanged."""
import pandas as pd

def rd(p,**k):
    try: return pd.read_csv(p,low_memory=False,**k)
    except (pd.errors.EmptyDataError,FileNotFoundError): return pd.DataFrame()

def daily(R,label):
    c=rd(f'{R}/charging_events.csv'); d=rd(f'{R}/daily_metrics.csv')
    if c.empty: return pd.DataFrame()
    e=c.groupby(['day','location_kind']).energy_kwh.sum().unstack(fill_value=0)/1000; e.columns=[f'energy_{k}_MWh' for k in e.columns]; e=e.reset_index(); e['run']=label
    return e
