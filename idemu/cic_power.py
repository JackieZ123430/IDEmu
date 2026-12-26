"""Lightweight observation of the single virtual CIC's own QNX power log."""
from pathlib import Path
import re
import threading
import time

_events = re.compile(rb'STRT_MP: (?:OPERATING STATE REACHED::([0-9A-Za-z_]+)|PHMIWrapper::(HMIReady|Shutdown))(?=[\r\n ])')

class Power:
    def __init__(self, folder):
        self.source = Path(folder) / 'ser0.txt'
        self.lock = threading.Lock()
        self.next_read = 0.
        self.reset()

    def reset(self):
        self.offset = 0
        self.tail = b''
        self.mode = None
        self.off = False

    def feed(self, block):
        data = self.tail + block
        for match in _events.finditer(data):
            mode, hmi = match.groups()
            if mode:
                self.mode = mode.decode('ascii')
                if mode == b'0':
                    self.off = True
            else:
                self.off = hmi == b'Shutdown'
        self.tail = data[-112:]

    def read(self):
        with self.lock:
            now = time.monotonic()
            if now >= self.next_read:
                self.next_read = now + .8
                try:
                    size = self.source.stat().st_size
                    if size < self.offset:
                        self.reset()
                    if size > self.offset:
                        with self.source.open('rb') as f:
                            f.seek(self.offset)
                            block = f.read(min(size - self.offset, 512 * 1024))
                            self.offset += len(block)
                        self.feed(block)
                except OSError:
                    # The file appears after QEMU has created its UARTs.
                    pass
            return self.mode, self.off
