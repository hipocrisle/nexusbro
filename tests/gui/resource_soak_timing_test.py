"""Exercise the actual sampler loop with a deterministic monotonic clock."""
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch
from resource_soak import Sampler


def simulate(cost, early=False):
    now = 0.0
    sampler = Sampler.__new__(Sampler)
    sampler.samples, sampler.error = [], None

    def sample():
        nonlocal now
        start = now
        now += cost if start == 0 else .30
        return {'start': start}

    class Stop:
        def is_set(self):
            return now >= 7200

        def wait(self, seconds):
            nonlocal now
            now += seconds - .015 if early and seconds > .02 else seconds

    sampler.stop, sampler.sample = Stop(), sample
    with TemporaryDirectory() as d, patch('resource_soak.time.monotonic', lambda: now):
        sampler.destination = Path(d) / 'samples.jsonl'
        sampler.run()
        assert sampler.error is None
        return [s['start'] for s in sampler.samples]


if __name__ == '__main__':
    assert simulate(.3) == list(range(0, 7200, 5))
    assert simulate(.001, early=True) == list(range(0, 7200, 5))
    assert simulate(11) == [0] + list(range(15, 7200, 5))
    print('Sampler cadence and missed-slot checks passed')
