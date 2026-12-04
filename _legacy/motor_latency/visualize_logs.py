from pathlib import Path
import matplotlib
matplotlib.use('Agg')
import matplotlib.pyplot as plt
import pandas as pd
import numpy as np

ROOT = Path(__file__).resolve().parents[2]
OUT = Path(__file__).resolve().parent
BASE = ROOT / 'Arduio'
RUN = BASE / 'Python/recordings/headless_20261129_164138_452001'
plt.rcParams.update({'axes.spines.top': False, 'axes.spines.right': False, 'font.size': 10})
files = sorted(BASE.rglob('motor_telemetry_*.csv'), key=lambda p: p.name)
fig, axes = plt.subplots(len(files), 2, figsize=(16, 2.6 * len(files)), layout='constrained')
for row, path in enumerate(files):
    df = pd.read_csv(path)
    for col, motor in enumerate((1, 2)):
        ax = axes[row, col]
        d = df[(df.motor_id == motor) & (df.command == 0x32)].sort_values('elapsed_ms')
        if d.empty:
            ax.text(.5, .5, f'Motor {motor}: no RPM samples', ha='center', transform=ax.transAxes)
            ax.set_title(path.stem.removeprefix('motor_telemetry_'))
            continue
        t = d.elapsed_ms / 1000
        ax.step(t, d.target, where='post', color='#2463a6', label='Reference', lw=1.4)
        ax.plot(t, -d.actual, color='#d76a21', label='Actual (-raw, existing UI convention)', lw=1)
        ax.set(title=f'{path.stem.removeprefix("motor_telemetry_")} | Motor {motor}', ylabel='RPM', xlabel='Elapsed time (s)')
        ax.grid(alpha=.2)
        if row == 0:
            ax.legend(fontsize=8)
fig.suptitle('Motor RPM: reference vs actual | all 9 recordings\nActual polarity reflected to match existing motor plot; independent recording clocks', fontsize=15)
fig.savefig(OUT / 'motor_all.png', dpi=145)
plt.close(fig)

# A readable full-size view of the latest telemetry recording.
df = pd.read_csv(files[-1])
fig, axes = plt.subplots(2, 2, figsize=(15, 8), layout='constrained')
for col, motor in enumerate((1, 2)):
    for row, (command, unit) in enumerate(((0x32, 'RPM'), (0x31, 'deg'))):
        d = df[(df.motor_id == motor) & (df.command == command)].sort_values('elapsed_ms')
        ax = axes[row, col]
        ax.step(d.elapsed_ms / 1000, d.target, where='post', label='Reference', color='#2463a6')
        ax.plot(d.elapsed_ms / 1000, -d.actual, label='Actual (-raw)', color='#d76a21', lw=1.2)
        ax.set(title=f'Motor {motor}: {unit}', xlabel='Elapsed time (s)', ylabel=unit)
        ax.grid(alpha=.2)
        ax.legend()
fig.suptitle(f'Latest telemetry: {files[-1].name}\nAngle reference integrates commanded RPM; actual polarity reflected', fontsize=14)
fig.savefig(OUT / 'motor_latest.png', dpi=160)
plt.close(fig)

s = pd.read_csv(RUN / 'latency/samples.csv')
assert s.latency_ms.notna().all()
fig, axes = plt.subplots(2, 2, figsize=(16, 10), layout='constrained')
ack = s[s.metric == 'Command ACK RTT']
ax = axes[0, 0]
ax.scatter(ack.time_s, ack.latency_ms, s=4, alpha=.35, color='#2463a6')
ax.set(title=f'Command ACK RTT | n={len(ack):,}', xlabel='Recording elapsed time (s)', ylabel='ms')
ax = axes[0, 1]
metrics = ['Serial write API', 'Arduino command handler', 'Arduino line-to-CAN call', 'CAN call duration', 'Feedback query-to-RX', 'Command ACK RTT']
data = [s.loc[s.metric == m, 'latency_ms'].to_numpy() for m in metrics]
means = [np.mean(v) for v in data]
p95 = [np.percentile(v, 95) for v in data]
y = np.arange(len(metrics))
ax.barh(y, means, color='#2463a6', alpha=.8, label='Mean')
ax.scatter(p95, y, marker='D', color='#d76a21', label='P95', zorder=3)
ax.set(yticks=y, yticklabels=metrics, xscale='log', xlabel='ms (log scale)', title='Software stages | pooled scenarios / motors')
ax.invert_yaxis()
ax.legend()
for yi, v in zip(y, means):
    ax.annotate(f'{v:.3f}', (v, yi), xytext=(5, 5), textcoords='offset points', fontsize=8)
r = s[s.metric == 'Command-to-feedback observation']
ax = axes[1, 0]
for motor, color in ((1, '#2463a6'), (2, '#d76a21')):
    d = r[r.motor_id == motor]
    ax.scatter(d.time_s, d.latency_ms, label=f'Motor {motor} (n={len(d)})', color=color, marker='o' if motor == 1 else '^', s=25)
ax.set(title='Rest-to-motion feedback observation', xlabel='Recording elapsed time (s)', ylabel='ms')
ax.legend()
ax = axes[1, 1]
groups, labels = [], []
for scenario, short in [('rest_to_motion_forward', 'Forward'), ('rest_to_motion_reverse', 'Reverse')]:
    for motor in (1, 2):
        d = r[(r.scenario == scenario) & (r.motor_id == motor)].latency_ms
        groups.append(d.to_numpy())
        labels.append(f'{short}\nM{motor} (n={len(d)})')
ax.boxplot(groups, tick_labels=labels, showmeans=True)
ax.set(title='Feedback observation by direction / motor', ylabel='ms')
for ax in axes.flat:
    ax.grid(alpha=.2)
fig.suptitle('Latency | 2026-11-29 16:41:38 recording\nStages overlap: do not sum. Feedback observation includes ~100 ms polling and driver sample age; not physical E2E.', fontsize=14)
fig.savefig(OUT / 'latency_summary.png', dpi=160)
plt.close(fig)
summary = s.groupby('metric').latency_ms.agg(['count', 'mean', 'median', 'max'])
summary['p95'] = s.groupby('metric').latency_ms.quantile(.95)
summary.to_csv(OUT / 'metrics.csv')
print(summary.to_string())
print(f'Motor recordings: {len(files)}; latest: {files[-1].name}')
print(OUT)
