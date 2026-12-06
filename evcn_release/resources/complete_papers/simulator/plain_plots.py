"""Basic plots of the recalculated Simulator values (default Matplotlib style).

The plots read only the CSV and JSON files written by reproduce.py. They are
plain views of the numbers, not the manuscript figures.
"""
import argparse
import json
from pathlib import Path

import matplotlib
matplotlib.use('Agg')
import matplotlib.pyplot as plt
import pandas as pd


def draw(output):
    output = Path(output)
    artifacts = output / 'artifacts'
    plots = output / 'plain_plots'
    plots.mkdir(exist_ok=True)
    table = artifacts / 'table3_selected_values.csv'
    if table.exists():
        values = pd.read_csv(table)
        for case, part in values.groupby('case', sort=False):
            indicators = list(dict.fromkeys(part['indicator']))
            fig, axes = plt.subplots(1, len(indicators), figsize=(3 * len(indicators), 3))
            for ax, indicator in zip(axes, indicators):
                rows = part[part['indicator'] == indicator]
                ax.bar(rows['response'], rows['value'])
                ax.set_title(indicator)
            fig.suptitle(f'Table 3 values, {case} (change against the normal day)')
            fig.tight_layout()
            fig.savefig(plots / f'table3_{case}.png')
            plt.close(fig)
    daily = artifacts / 'daily_w20.csv'
    if daily.exists():
        days = pd.read_csv(daily).groupby('day')['energy_per_ev_kwh'].mean()
        fig, ax = plt.subplots()
        ax.plot(days.index, days.values, marker='o')
        ax.set_xlabel('Day')
        ax.set_ylabel('Charged energy per EV (kWh), mean of the runs')
        ax.set_title('Monte Carlo normal assessment')
        fig.savefig(plots / 'monte_carlo_daily_energy.png')
        plt.close(fig)
    for name, key in [('normal_six_values.json', 'district_weekday_uf_mean'),
                      ('normal_berlin_values.json', 'area_weekday_uf_mean')]:
        path = artifacts / name
        if not path.exists():
            continue
        record = json.loads(path.read_text())
        fig, axes = plt.subplots(1, 2, figsize=(10, 3.5))
        uf = record[key]
        axes[0].bar(list(uf), list(uf.values()))
        axes[0].set_title('Weekday mean utilisation factor')
        axes[0].tick_params(axis='x', labelrotation=90)
        peak = record['peak_charging_kw_per_ev']
        axes[1].bar(list(peak), list(peak.values()))
        axes[1].set_title('Peak charging power per EV (kW)')
        fig.tight_layout()
        fig.savefig(plots / name.replace('.json', '.png'))
        plt.close(fig)
    return sorted(p.name for p in plots.glob('*.png'))


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--output', type=Path, required=True)
    print(json.dumps(draw(parser.parse_args().output)))
