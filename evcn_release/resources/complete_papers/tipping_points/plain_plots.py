"""Basic plots of the recalculated Tipping Points values (default Matplotlib style).

The plots read only the CSV files written by reproduce.py. They are plain views
of the numbers, not the manuscript figures.
"""
import argparse
import json
from pathlib import Path

import matplotlib
matplotlib.use('Agg')
import matplotlib.pyplot as plt
import pandas as pd

METRICS = ['uf_increase_pct', 'uf_recovery_h', 'connection_reliability_change',
           'waiting_time_change_min', 'voltage_deviation_change_pu', 'thermal_loading_change']


def draw(output):
    output = Path(output)
    plots = output / 'plain_plots'
    plots.mkdir(exist_ok=True)
    selected = pd.read_csv(output / 'data/selected84_paper_values.csv')
    fig, axes = plt.subplots(3, 2, figsize=(10, 10))
    for ax, metric in zip(axes.flat, METRICS):
        for configuration, part in selected.groupby('configuration', sort=False):
            part = part.sort_values('duration_h')
            ax.plot(part['duration_h'], part[metric], marker='o', label=configuration)
        ax.set_title(metric)
        ax.set_xlabel('Outage duration (h)')
    axes[0, 0].legend()
    fig.suptitle('Selected 84 conditions (Tables 3 and 4)')
    fig.tight_layout()
    fig.savefig(plots / 'selected84_values.png')
    plt.close(fig)
    curves = pd.read_csv(output / 'data/uf_curves_all180.csv')
    d4 = curves[curves['configuration'] == 'D4']
    fig, ax = plt.subplots(figsize=(8, 5))
    for duration, part in d4.groupby('duration_h'):
        ax.plot(part['hours_after_restoration'], part['smoothed_uf_increase_percent'], label=f'{duration:g} h')
    ax.set_xlabel('Hours after power restoration')
    ax.set_ylabel('Smoothed utilisation factor increase (%)')
    ax.set_title('D4 utilisation trajectories')
    ax.legend()
    fig.savefig(plots / 'd4_uf_trajectories.png')
    plt.close(fig)
    return sorted(p.name for p in plots.glob('*.png'))


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--output', type=Path, required=True)
    print(json.dumps(draw(parser.parse_args().output)))
