"""In-memory monitoring of sensor cadence and confirmed running peaks."""

from collections import deque
from itertools import pairwise
from statistics import median


def cadence(reports, loop_interval):
    """Wait for ten intervals before evaluating the 20% late-report threshold."""
    if len(reports) < 11:
        return None, None, False
    intervals = [b - a for a, b in pairwise(reports)]
    typical = median(intervals)
    deadline = 2 * max(typical, loop_interval)
    late = sum(delta > deadline for delta in intervals)
    return typical, round(100 * late / len(intervals), 1), late * 5 >= len(intervals)


class RunningPeak:
    """Monotonic queue of lower bounds from adjacent independent reports."""

    def __init__(self):
        self.elapsed = 0
        self.last = self.previous = self.stamp = None
        self.peaks = deque()

    @property
    def peak(self):
        return self.peaks[0][1] if self.peaks else 0

    def update(self, now, on, stamp, value, interval):
        if self.last is not None and on and now - self.last <= 2 * interval:
            self.elapsed += now - self.last
        else:
            self.previous = None
        self.last = now if on else None
        while self.peaks and self.elapsed - self.peaks[0][0] >= 1800:
            self.peaks.popleft()
        if not value or value < 0:
            self.previous = None
        elif stamp != self.stamp:
            if self.previous:
                confirmed = min(self.previous, value)
                while self.peaks and self.peaks[-1][1] <= confirmed:
                    self.peaks.pop()
                self.peaks.append((self.elapsed, confirmed))
            self.previous = value
        self.stamp = stamp
