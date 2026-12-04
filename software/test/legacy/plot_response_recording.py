"""Plot raw target/RPM feedback on the MCU clock, without reflecting signs."""
import argparse
import csv
from collections import defaultdict
from pathlib import Path


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('csv', type=Path)
    args = parser.parse_args()
    import matplotlib
    matplotlib.use('Agg')
    import matplotlib.pyplot as plt
    data = defaultdict(lambda: defaultdict(list))
    epoch, previous, first = 0, None, None
    with args.csv.open(newline='', encoding='utf-8-sig') as stream:
        for row in csv.DictReader(stream):
            if row['event'] not in ('T', 'F'):
                continue
            raw = int(row['a'])
            if previous is not None and previous - raw > 2**31:
                epoch += 2**32
            previous = raw
            timestamp = epoch + raw
            if first is None:
                first = timestamp
            data[row['motor_id']][row['event']].append(((timestamp - first) / 1e6, int(row['status'])))
    if not data:
        raise ValueError('No target or feedback records in CSV')
    fig, axes = plt.subplots(len(data), 1, figsize=(13, 3.7 * len(data)), sharex=True,
                             squeeze=False, layout='constrained')
    for ax, motor in zip(axes.flat, sorted(data)):
        target = data[motor]['T']
        actual = data[motor]['F']
        if target:
            ax.step(*zip(*target), where='post', color='#1765ad', linewidth=1.7, label='Target RPM (CAN call return)')
        if actual:
            ax.plot(*zip(*actual), color='#d35400', marker='o', markersize=3,
                    linewidth=.8, label='Actual RPM (RX; raw sign)')
        ax.axhline(2, color='gray', linestyle=':', linewidth=.7)
        ax.axhline(-2, color='gray', linestyle=':', linewidth=.7)
        ax.set(title=f'Motor {motor} | Target records: {len(target)} | RPM replies: {len(actual)}', ylabel='Motor speed (RPM)')
        ax.grid(alpha=.25)
        ax.legend(loc='upper right', fontsize=8)
        ax.margins(y=.25)
    axes[-1, 0].set_xlabel('MCU elapsed time since first target/feedback record (s)')
    fig.suptitle('Reciprocating Motion: Command and Received RPM', fontsize=16, fontweight='bold')
    run_name = args.csv.parent.name if args.csv.stem == 'latency' else args.csv.stem
    output = Path(__file__).resolve().parents[1] / 'logger' / '_logs' / 'analysis' / run_name / 'reciprocating_motion.png'
    output.parent.mkdir(parents=True, exist_ok=True)
    fig.savefig(output, dpi=200)
    plt.close(fig)
    print(output.resolve())
    for motor in sorted(data):
        values = [rpm for _, rpm in data[motor]['F']]
        if values:
            print(f'Motor {motor}: received RPM range [{min(values)}, {max(values)}]')


if __name__ == '__main__':
    main()
