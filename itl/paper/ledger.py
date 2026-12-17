"""Append-only event ledger (L016). One JSON object per line.

Streams are kept separate on purpose:
  source_observation  what an instructor/channel claimed (never counted as our result)
  setup / no_setup    what our scanners saw
  eligibility         contract checks and rejections
  paper_fill / paper_exit / mark   simulated activity for a profile
  cash                deposits and withdrawals (kept out of performance)
  halt                risk gate stops and manual resets
Records are never edited; corrections are new events that reference the old id.
"""
import hashlib
import json
import os
import time

VALIDATED_TYPES = {'setup', 'paper_fill', 'paper_exit', 'outcome'}
SOURCE_TYPES = {'source_observation'}


def event_id(ev):
    core = {k: v for k, v in ev.items() if k not in ('id', 'recorded_at')}
    return hashlib.sha1(json.dumps(core, sort_keys=True, default=str).encode()).hexdigest()[:12]


class Ledger:
    def __init__(self, path):
        self.path = path
        self._ids = set()
        if os.path.exists(path):
            for ev in self.read():
                self._ids.add(ev['id'])

    def read(self):
        if not os.path.exists(self.path):
            return []
        with open(self.path) as f:
            return [json.loads(line) for line in f if line.strip()]

    def append(self, ev, now=None):
        """Append if new. Duplicate events (same content) are ignored, so reruns are safe."""
        ev = dict(ev)
        ev['id'] = ev.get('id') or event_id(ev)
        if ev['id'] in self._ids:
            return None
        if ev.get('type') in SOURCE_TYPES and ev.get('counts_as_validated'):
            raise ValueError('source observations can never count as validated results')
        ev['recorded_at'] = int(now or time.time())
        os.makedirs(os.path.dirname(self.path) or '.', exist_ok=True)
        with open(self.path, 'a') as f:
            f.write(json.dumps(ev, sort_keys=True, default=str) + '\n')
        self._ids.add(ev['id'])
        return ev

    def of(self, *types, profile=None):
        return [e for e in self.read() if e.get('type') in types and (profile is None or e.get('profile') == profile)]
