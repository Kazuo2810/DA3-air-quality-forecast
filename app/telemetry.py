"""Bounded in-process request timings; contains no tokens, subjects or query strings."""
from collections import deque
from threading import Lock

import numpy as np


class RequestMetrics:
    def __init__(self, capacity=512):
        self.samples = deque(maxlen=capacity)
        self.lock = Lock()

    def record(self, route, status, milliseconds):
        with self.lock:
            self.samples.append((route, status, milliseconds))

    def summary(self):
        with self.lock:
            samples = list(self.samples)
        output = []
        for route in sorted({item[0] for item in samples}):
            rows = [item for item in samples if item[0] == route]
            values = [item[2] for item in rows]
            output.append({"route": route, "requests": len(rows),
                           "errors": sum(item[1] >= 400 for item in rows),
                           "p50_ms": round(float(np.percentile(values, 50)), 2),
                           "p95_ms": round(float(np.percentile(values, 95)), 2)})
        return output
