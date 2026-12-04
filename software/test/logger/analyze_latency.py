"""Analyze latency CSVs offline; never infer physical E2E from stage sums."""
import argparse
import csv
import json
import math
import statistics
from collections import Counter, defaultdict
from pathlib import Path


def percentile(values, p):
    values = sorted(values)
    position = (len(values) - 1) * p
    lo, hi = math.floor(position), math.ceil(position)
    return values[lo] + (values[hi] - values[lo]) * (position - lo)


def analyze(path):
    with Path(path).open(newline='', encoding='utf-8-sig') as stream:
        rows = list(csv.DictReader(stream))
    commands = {}
    quality = Counter()
    samples = []
    for row in rows:
        if row['event'] == 'command':
            if row['seq'] in commands:
                raise ValueError('Duplicate command sequence: do not combine recording sessions')
            commands[row['seq']] = row
    origin = min((int(r['pc_ns']) for r in rows), default=0)

    def add(metric, ns, row, cmd=None, axis=''):
        if ns < 0:
            quality['negative_interval_rejected'] += 1
            return
        samples.append(dict(metric=metric, latency_ms=ns / 1e6,
                            time_s=(int(row['pc_ns']) - origin) / 1e9,
                            scenario=(cmd or row).get('scenario') or 'vision_all',
                            motor_id=axis, seq=row['seq']))

    seen_vision = set()
    seen_events = set()
    for row in rows:
        event = row['event']
        details = json.loads(row['details'])
        if event == 'vision':
            key = details.get('session'), details.get('frame_id')
            if key in seen_vision:
                quality['duplicate_vision'] += 1
                continue
            seen_vision.add(key)
            timing = details.get('timing') or {}
            if timing:
                if details.get('shared_clock') and details.get('transport') != 'in_process':
                    add('Vision IPC and scheduling', details['received_ns'] - timing['result_ready_ns'], row)
                if timing.get('inference_begin_ns') is not None:
                    add('Capture buffer wait', timing['inference_begin_ns'] - timing['frame_available_ns'], row)
                    add('Detection and target selection', timing['result_ready_ns'] - timing['inference_begin_ns'], row)
                add('Camera read duration', timing['frame_available_ns'] - timing['capture_begin_ns'], row)
                add('Vision processing', timing['result_ready_ns'] - timing['frame_available_ns'], row)
            else:
                quality['vision_without_timing'] += 1
        elif event == 'command':
            add('Serial write API', details['write_end_ns'] - int(row['pc_ns']), row)
            vision = details.get('vision')
            if vision:
                add('PC receive-to-write', int(row['pc_ns']) - vision['received_ns'], row)
                add('PC result handling', vision['stored_ns'] - vision['received_ns'], row)
                add('Controller wait', vision['selected_ns'] - vision['stored_ns'], row)
                timing = vision.get('timing') or {}
                if timing and vision.get('shared_clock'):
                    add('Frame available-to-write', int(row['pc_ns']) - timing['frame_available_ns'], row)
        elif event in ('C', 'B', 'E', 'R'):
            cmd = commands.get(row['seq'])
            if cmd is None:
                quality['orphan_' + event] += 1
                continue
            key = event, row['seq'], row['motor_id']
            if key in seen_events:
                quality['duplicate_' + event] += 1
                continue
            seen_events.add(key)
            status = int(row['status'])
            if event == 'C':
                quality[f'command_status_{status}'] += 1
                add('Command ACK RTT', int(row['pc_ns']) - int(cmd['pc_ns']), row, cmd)
                add('Arduino command handler', int(row['a']) * 1000, row, cmd)
            elif event == 'B':
                add('Arduino line-to-CAN call', int(row['a']) * 1000, row, cmd, row['motor_id'])
            elif event == 'E':
                quality[f'CAN_status_{status}'] += 1
                if status == 0:
                    add('CAN call duration', int(row['a']) * 1000, row, cmd, row['motor_id'])
            elif event == 'R':
                quality[f'response_status_{status}'] += 1
                if status == 0:
                    add('Command-to-feedback observation', int(row['a']) * 1000, row, cmd, row['motor_id'])
                    add('Feedback query-to-RX', int(row['b']) * 1000, row, cmd, row['motor_id'])
                    vision = json.loads(cmd['details']).get('vision') or {}
                    if vision.get('shared_clock') and vision.get('timing'):
                        add('Frame available-to-feedback report',
                            int(row['pc_ns']) - vision['timing']['frame_available_ns'],
                            row, cmd, row['motor_id'])
        elif event == 'D':
            quality['firmware_events_dropped'] += int(row['a'])
        elif event in ('rx_error', 'rx_overflow', 'write_failed', 'invalid_rx'):
            quality[event] += 1
        elif event == 'Q':
            quality['feedback_axis_censored'] += 1
        elif event == 'H':
            quality['firmware_handshakes'] += 1
    quality['commands'] = len(commands)
    acknowledged = {r['seq'] for r in rows if r['event'] == 'C'}
    quality['missing_command_ack'] = len(set(commands) - acknowledged)
    quality['vision_frames_received'] = len(seen_vision)
    used = [(v['session'], v['frame_id']) for c in commands.values()
            if (v := json.loads(c['details']).get('vision'))]
    quality['vision_frames_used'] = len(set(used))
    quality['vision_frames_not_selected'] = len(seen_vision - set(used))
    quality['reused_frame_commands'] = len(used) - len(set(used))
    candidates = {(r['seq'], r['motor_id']) for r in rows if r['event'] == 'A'}
    finished = {(r['seq'], r['motor_id']) for r in rows if r['event'] == 'R'}
    quality['response_candidates'] = len(candidates)
    quality['response_candidates_without_outcome'] = len(candidates - finished)
    return samples, quality


def summarize(samples):
    groups = defaultdict(list)
    for s in samples:
        groups[s['metric'], s['scenario'], s['motor_id']].append(s['latency_ms'])
    result = []
    for (metric, scenario, axis), values in sorted(groups.items()):
        result.append(dict(metric=metric, scenario=scenario, motor_id=axis, n=len(values),
                           mean_ms=statistics.mean(values),
                           std_ms=statistics.stdev(values) if len(values) > 1 else '',
                           min_ms=min(values), max_ms=max(values),
                           p95_ms=percentile(values, .95), p99_ms=percentile(values, .99)))
    return result


def write_csv(path, rows):
    if not rows:
        return
    with path.open('w', newline='', encoding='utf-8-sig') as stream:
        writer = csv.DictWriter(stream, fieldnames=list(rows[0]))
        writer.writeheader()
        writer.writerows(rows)


def plots(samples, directory):
    import matplotlib
    matplotlib.use('Agg')
    import matplotlib.pyplot as plt
    groups = defaultdict(list)
    for sample in samples:
        label = sample['metric'] + ' / ' + sample['scenario']
        if sample['motor_id']:
            label += ' / Motor ' + sample['motor_id']
        groups[label].append(sample)
    if not groups:
        return
    labels = list(groups)
    fig, ax = plt.subplots(figsize=(12, max(5, len(labels) * .35)))
    ax.boxplot([[s['latency_ms'] for s in groups[k]] for k in labels], orientation='horizontal',
               tick_labels=labels, showfliers=True)
    ax.set(title='Latency by Stage and Scenario', xlabel='Latency (ms)')
    fig.tight_layout()
    fig.savefig(directory / 'stage_latency.png', dpi=200)
    plt.close(fig)
    # One metric per panel: different definitions and scales must remain readable.
    by_metric = defaultdict(list)
    for sample in samples:
        by_metric[sample['metric']].append(sample)
    preferred = ['Vision processing', 'PC receive-to-write', 'Frame available-to-write',
                 'Command ACK RTT', 'Arduino command handler', 'CAN call duration']
    metrics = [m for m in preferred if m in by_metric]
    metrics += [m for m in by_metric if m not in metrics]
    scenarios = sorted({s['scenario'] for s in samples})
    palette = dict(zip(scenarios, plt.get_cmap('tab10').colors))
    for page, start in enumerate(range(0, len(metrics), 6)):
        batch = metrics[start:start + 6]
        fig, axes = plt.subplots(math.ceil(len(batch) / 2), 2, figsize=(14, 3.5 * math.ceil(len(batch) / 2)),
                                 squeeze=False, layout='constrained')
        for ax, metric in zip(axes.flat, batch):
            values = by_metric[metric]
            series = defaultdict(list)
            for sample in values:
                series[sample['scenario'], sample['motor_id']].append(sample)
            for (scenario, axis), points in series.items():
                label = scenario.replace('_', ' ').title()
                if axis:
                    label += ' / M' + axis
                ax.scatter([s['time_s'] for s in points], [s['latency_ms'] for s in points],
                           label=label, color=palette.get(scenario, 'gray'), s=15,
                           marker={'1': 'o', '2': '^'}.get(axis, 'o'), alpha=.75)
            delays = [s['latency_ms'] for s in values]
            median = statistics.median(delays)
            # Keep every outlier; explicitly label the nonlinear axis when needed.
            if max(delays) > max(1, median * 15):
                ax.set_yscale('symlog', linthresh=max(.01, median))
                ax.set_ylabel('Latency (ms; symlog scale)')
            else:
                ax.set_ylim(bottom=0)
                ax.set_ylabel('Latency (ms)')
            peak = max(values, key=lambda sample: sample['latency_ms'])
            ax.annotate(f"Max {peak['latency_ms']:.3f} ms", (peak['time_s'], peak['latency_ms']),
                        xytext=(5, -15), textcoords='offset points', fontsize=8,
                        bbox=dict(facecolor='white', alpha=.8, edgecolor='none'))
            ax.set_title(f'{metric}  |  N = {len(values)}', fontsize=11, fontweight='bold')
            ax.set_xlabel('Recording elapsed time (s)')
            ax.grid(True, alpha=.25, which='both')
            ax.legend(fontsize=7, loc='best')
        for ax in list(axes.flat)[len(batch):]:
            ax.set_visible(False)
        fig.suptitle('Latency over Time' if page == 0 else 'Latency over Time - Additional Metrics',
                     fontsize=17, fontweight='bold')
        filename = 'latency_over_time.png' if page == 0 else f'latency_over_time_details_{page:02d}.png'
        fig.savefig(directory / filename, dpi=200)
        plt.close(fig)
    fig, ax = plt.subplots(figsize=(10, 5))
    found = False
    for label in labels:
        if label.startswith('Command-to-feedback observation /'):
            ax.hist([s['latency_ms'] for s in groups[label]], bins='auto', alpha=.5, label=label)
            found = True
    ax.set(title='Command-to-Feedback Observation Latency Distribution',
           xlabel='Latency (ms)', ylabel='Count')
    if found:
        ax.legend(fontsize=7)
    else:
        ax.text(.5, .5, 'No qualifying rest-to-motion feedback samples', ha='center', transform=ax.transAxes)
    fig.tight_layout()
    fig.savefig(directory / 'feedback_distribution.png', dpi=200)
    plt.close(fig)
    records = summarize(samples)
    for start in range(0, len(records), 18):
        batch = records[start:start + 18]
        cells = []
        for row in batch:
            label = row['metric'] + '\n' + row['scenario']
            if row['motor_id']:
                label += ' / M' + row['motor_id']
            cells.append([label, row['n']] + [f'{row[k]:.3f}' if row[k] != '' else 'N/A'
                          for k in ('mean_ms', 'std_ms', 'min_ms', 'max_ms', 'p95_ms', 'p99_ms')])
        fig, ax = plt.subplots(figsize=(16, max(3, len(batch) * .7)))
        ax.axis('off')
        ax.set_title('Latency Statistics (ms)')
        table = ax.table(cellText=cells, colLabels=['Metric / Scenario', 'N', 'Mean', 'Std', 'Min', 'Max', 'P95', 'P99'],
                         colWidths=[.4, .06, .09, .09, .09, .09, .09, .09], loc='center')
        table.auto_set_font_size(False)
        table.set_fontsize(8)
        table.scale(1, 2.7)
        fig.tight_layout()
        fig.savefig(directory / f'statistics_{start // 18 + 1:02d}.png', dpi=200)
        plt.close(fig)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('csv', type=Path)
    parser.add_argument('--output', type=Path)
    args = parser.parse_args()
    run_name = args.csv.parent.name if args.csv.stem == 'latency' else args.csv.stem
    directory = args.output or Path(__file__).resolve().parent / '_logs' / 'analysis' / run_name
    directory.mkdir(parents=True, exist_ok=True)
    samples, quality = analyze(args.csv)
    write_csv(directory / 'samples.csv', samples)
    write_csv(directory / 'summary.csv', summarize(samples))
    metadata_path = args.csv.with_suffix('.metadata.json')
    metadata = json.loads(metadata_path.read_text(encoding='utf-8')) if metadata_path.exists() else {}
    quality['metadata_missing'] = int(not metadata_path.exists())
    quality['pc_log_dropped'] = metadata.get('pc_log_dropped', 0)
    quality['writer_errors'] = int(bool(metadata.get('writer_error')))
    quality['receiver_errors'] = int(bool(metadata.get('rx_error')))
    if metadata.get('commands_sent') is not None:
        quality['command_records_missing'] = max(0, metadata['commands_sent'] - quality['commands'])
    (directory / 'quality.json').write_text(json.dumps(dict(quality), indent=2), encoding='utf-8')
    metadata['vision_configs'] = []
    with args.csv.open(newline='', encoding='utf-8-sig') as stream:
        for row in csv.DictReader(stream):
            if row['event'] == 'vision_config':
                metadata['vision_configs'].append(json.loads(row['details']))
    (directory / 'conditions.json').write_text(json.dumps(metadata, indent=2), encoding='utf-8')
    plots(samples, directory)
    print(json.dumps(dict(quality), indent=2))
    print(f'Results: {directory}; physical E2E was not measured.')


if __name__ == '__main__':
    main()
