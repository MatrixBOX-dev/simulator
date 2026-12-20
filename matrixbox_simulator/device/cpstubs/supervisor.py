"""Stand-in for CircuitPython's `supervisor`. Only ticks_ms(), the
allocation-free millisecond clock apps use for frame timing."""

import time

# Like the device, the count wraps at 2**29 so apps that time things with it
# have to handle the wrap there too.
# https://docs.circuitpython.org/en/latest/shared-bindings/supervisor/#supervisor.ticks_ms
TICKS_PERIOD = 1 << 29


def ticks_ms() -> int:
    return int(time.monotonic() * 1000) % TICKS_PERIOD
