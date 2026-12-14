"""Read a downloaded repeat-sleep diagnostic artifact without exposing OS IDs."""
import json
from pathlib import Path
import statistics
import sys

MIB = 1024**2


def windows(samples):
    # Compare only fully observed native groups after the same six Supers slept.
    quiet = []
    for end in (150, 315, 480, 645, 810):
        if quiet:
            assert any(r['topology'] and r['topology'][2] == 2
                       for r in samples if end-140 <= r['elapsed_seconds'] < end-55), 'Missing four-way wake'
        rows = [r for r in samples if end-35 <= r['elapsed_seconds'] < end
                and r['native_members_complete'] and not r['skipped_stale_native_members']
                and r['topology'] and r['topology'][2] == 6]
        assert len(rows) >= 3, 'Insufficient stable samples at %ss' % end
        quiet.append(rows)
    assert len({tuple(r['topology']) for group in quiet for r in group}) == 1, 'State changed'
    return quiet


def profile_slopes(samples):
    """MiB/minute. Drop startup and require stable, independent native groups."""
    groups = ('audio', 'selected', 'quiet')
    points = []
    for row in samples:
        t = row['elapsed_seconds']
        if not (120 <= t < 780 and row['native_members_complete'] and not row['skipped_stale_native_members']):
            continue
        if not row['topology'] or row['topology'][-2:] != [24, 1000]:
            continue
        totals = [sum(v['private_bytes'] for k, v in row['cohorts'].items()
                      if k.startswith(group + '.')) for group in groups]
        if all(totals):
            points.append((t/60, *[n/MIB for n in totals]))
    assert len(points) >= 120, 'Insufficient comparable samples'
    times, *values = zip(*points)
    return {group: round(statistics.linear_regression(times, seq).slope, 3)
            for group, seq in zip(groups, values)}


def compare(directory):
    root = Path(directory)
    meta = json.loads((root / 'results.json').read_text())
    assert meta['completed'] and meta['diagnostic_pilot'] and not meta['acceptance_passed']
    samples = list(map(json.loads, (root / 'samples.jsonl').read_text().splitlines()))
    assert len(samples) == meta['samples_count']
    for row in samples:
        for key in ('private_bytes', 'processes'):
            assert sum(role[key] for role in row['roles'].values()) == row['owned'][key]
    if 'diagnostic_idle_seconds' not in meta:
        assert meta['native_ui_cycles'] == 0
        print(meta['platform'], meta.get('audio_seconds', 2), meta.get('report_every', 1),
              meta['media_receipt_count'], profile_slopes(samples))
        return
    assert meta['diagnostic_idle_seconds'] == 90 and meta['native_ui_cycles'] == 16
    groups = windows(samples)
    print(meta['platform'], meta['private_metric'], 'MiB, 0/4/8/12/16 wakes, delta')
    roles = sorted({key for group in groups for row in group for key in row['roles']})
    for key in ['total'] + roles:
        def entry(row):
            return row['owned'] if key == 'total' else row['roles'].get(key, {})
        values = [statistics.median(entry(r).get('private_bytes', 0) for r in group)/MIB for group in groups]
        counts = [statistics.median(entry(r).get('processes', 0) for r in group) for group in groups]
        print(key, *(round(x, 2) for x in values), round(values[-1]-values[0], 2), counts)


if __name__ == '__main__':
    for directory in sys.argv[1:]:
        compare(directory)
