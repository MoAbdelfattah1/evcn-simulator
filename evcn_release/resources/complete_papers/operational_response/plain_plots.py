"""Basic plots of the recalculated Operational Response values (default Matplotlib style).

The plots read only the JSON and CSV files written by the grid and partial
charging calculations. They are plain views of the numbers, not the manuscript
figures.
"""
import argparse
import json
from pathlib import Path

import matplotlib
matplotlib.use('Agg')
import matplotlib.pyplot as plt
import pandas as pd

CALCULATED = 'grid/runtime_tree/86_results_plain_durations_reference_rules_20261012_v4/audit/calculated_grid_full'


def draw(output):
    output = Path(output)
    plots = output / 'plain_plots'
    plots.mkdir(exist_ok=True)
    curves = pd.DataFrame(json.loads((output / CALCULATED / 'figure3_duration_curves.json').read_text()))
    metrics = list(dict.fromkeys(curves['metric']))
    fig, axes = plt.subplots(2, 2, figsize=(10, 7))
    for ax, metric in zip(axes.flat, metrics):
        part = curves[curves['metric'] == metric].sort_values('duration_h')
        ax.plot(part['duration_h'], part['mean'], marker='o', label='both grid controls')
        ax.plot(part['duration_h'], part['baseline_mean'], marker='o', label='no grid control')
        ax.set_title(metric)
        ax.set_xlabel('Outage duration (h)')
    axes[0, 0].legend()
    fig.suptitle('Mean of five seeds by outage duration')
    fig.tight_layout()
    fig.savefig(plots / 'grid_duration_means.png')
    plt.close(fig)
    events = json.loads((output / CALCULATED / 'Figure4_calculated_values.json').read_text())['ev']
    durations = [int(key) for key in events]
    fig, ax = plt.subplots()
    ax.plot(durations, [events[key]['trips_tot'] for key in events], marker='o', label='trips')
    ax.plot(durations, [events[key]['sheds_tot'] for key in events], marker='o', label='sheds')
    ax.set_xlabel('Outage duration (h)')
    ax.set_ylabel('Mean events per run')
    ax.legend()
    fig.savefig(plots / 'grid_event_counts.png')
    plt.close(fig)
    means = pd.read_csv(output / 'partial_charging/all_recalculated_means.csv')
    for controls, block in means.groupby('grid_controls'):
        metrics = list(dict.fromkeys(block['metric']))
        fig, axes = plt.subplots(1, len(metrics), figsize=(4 * len(metrics), 3.5))
        for ax, metric in zip(axes, metrics):
            for limit, part in block[block['metric'] == metric].groupby('limit_pct'):
                part = part.sort_values('duration_h')
                ax.plot(part['duration_h'], part['plotted_value'], marker='o', label=f'{limit} %')
            ax.set_title(metric)
            ax.set_xlabel('Outage duration (h)')
        axes[0].legend()
        fig.suptitle(f'Partial charging: plotted values of the means (change against full charging), grid controls {controls}')
        fig.tight_layout()
        fig.savefig(plots / f'partial_charging_means_grid_{controls}.png')
        plt.close(fig)
    return sorted(p.name for p in plots.glob('*.png'))


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--output', type=Path, required=True)
    print(json.dumps(draw(parser.parse_args().output)))
