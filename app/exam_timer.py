"""Persistent cumulative practice time and a short editor-presence lease."""
import json
import secrets
import threading
import time

LIMIT_MS = 20 * 60 * 1000
LEASE_MS = 3000
MAX_BYTES = 1 << 20
MAX_EXPIRED = 1024


def wall_ms():
    return time.time_ns() // 1_000_000


def mono_ms():
    return time.monotonic_ns() // 1_000_000


class ExamTimers:
    def __init__(self, home, read, write, clock=wall_ms, monotonic=mono_ms):
        self.path = home / 'coding-timers-v2.json'
        self.legacy = home / 'coding-timers.json'
        self.read, self.write = read, write
        self.clock, self.monotonic = clock, monotonic
        self.guard = threading.Lock()
        self.checking = {}
        self.lease = None
        self.last = {}
        self.editor = None

    def store(self):
        raw = self.read(self.path, MAX_BYTES) or self.read(self.legacy, MAX_BYTES)
        if not raw:
            return {'active': {}, 'expired': []}
        state = json.loads(raw)
        if not isinstance(state, dict) or not isinstance(state.get('active'), dict) or not isinstance(state.get('expired'), list):
            raise ValueError('编程计时记录无法读取；原做题记录未改动。')
        for key, record in state['active'].items():
            if (not isinstance(record, dict) or record.get('id') != key
                    or not isinstance(record.get('attempt'), str)
                    or record.get('status') not in ('active', 'expired', 'passed')):
                raise ValueError('编程计时记录无法读取；原做题记录未改动。')
            if 'left' in record:
                if type(record['left']) != int or not 0 <= record['left'] <= LIMIT_MS:
                    raise ValueError('编程计时剩余值无效。')
            elif type(record.get('deadline')) != int:
                raise ValueError('旧版编程计时的截止时间无效。')
        return state

    def save(self, state):
        raw = json.dumps(state, ensure_ascii=False, separators=(',', ':')).encode()
        if len(raw) > MAX_BYTES:
            raise ValueError('编程计时记录超出大小限制。')
        self.write(self.path, raw)

    def expire(self, state, record, at):
        record.update(status='expired', left=0, deadline=at)
        state['expired'] = (state['expired'] + [dict(record)])[-MAX_EXPIRED:]

    def settled(self, now, tick):
        state = self.store()
        changed = False
        for key, record in state['active'].items():
            if record['status'] != 'active':
                continue
            if 'left' not in record:
                record['left'] = min(LIMIT_MS, max(0, record['deadline'] - now))
                changed = True
            if self.lease and self.lease['id'] == key:
                lease = self.lease
                if tick < lease['until']:
                    continue
                # The debit for this lease was already persisted at renewal.
                at = lease['wall'] + lease['span']
            else:
                at = min(now, record.get('deadline') or now)
            if record['left'] == 0:
                self.expire(state, record, at)
                changed = True
        if changed:
            self.save(state)
        if self.lease and tick >= self.lease['until']:
            self.lease = None
        return state

    def snapshot(self, record, now, tick, id):
        if not record:
            return dict(id=id, attempt=None, deadline=None, serverNow=now,
                        status='inactive', checking=False, left=LIMIT_MS, running=False)
        running = bool(self.lease and self.lease['id'] == id)
        left = record.get('left', 0)
        if running:
            left += self.lease['until'] - tick
        return dict(record, serverNow=now, left=left, running=running,
                    checking=self.checking.get(id) == record['attempt'])

    def pause(self, state, tick):
        lease = self.lease
        if lease:
            record = state['active'][lease['id']]
            record['left'] += lease['until'] - tick
            record['deadline'] = None
            self.save(state)
            self.lease = None

    def renew(self, state, record, owner, now, tick):
        left = record['left']
        if self.lease:
            left += self.lease['until'] - tick
        span = min(left, LEASE_MS)
        record.update(left=left-span, deadline=now+span)
        self.save(state)
        self.lease = dict(id=record['id'], owner=owner, until=tick+span, wall=now, span=span)

    def request(self, id, op, owner=None, seq=None):
        if op not in ('enter', 'pulse', 'pause', 'status', 'retry'):
            raise ValueError('不支持的计时操作。')
        with self.guard:
            now, tick = self.clock(), self.monotonic()
            state = self.settled(now, tick)
            record = state['active'].get(id)
            if op == 'status':
                return self.snapshot(record, now, tick, id)
            if not isinstance(owner, str) or len(owner) != 32 or any(c not in '0123456789abcdef' for c in owner) or type(seq) != int or not 1 <= seq <= 2**53-1:
                raise ValueError('无效的编辑页计时会话。')
            if seq <= self.last.get(owner, 0):
                return self.snapshot(record, now, tick, id)
            self.last[owner] = seq
            owned = self.lease and self.lease['owner'] == owner and self.lease['id'] == id
            editor = (owner, id)
            if op == 'pause':
                if owned:
                    self.pause(state, tick)
                if self.editor == editor:
                    self.editor = None
            elif op != 'pulse' or self.editor == editor:
                if self.checking.get(id):
                    raise ValueError('请等待本次提交结果。')
                if (record is None and op == 'enter') or (op == 'retry' and record and record['status'] in ('expired', 'passed')):
                    record = state['active'][id] = dict(id=id, attempt=secrets.token_hex(12),
                                                       status='active', left=LIMIT_MS, deadline=None)
                if record and record['status'] == 'active':
                    if self.lease and not owned:
                        self.pause(state, tick)
                    self.renew(state, record, owner, now, tick)
                    self.editor = editor
            return self.snapshot(record, now, tick, id)

    def begin(self, id, owner, submit=False):
        with self.guard:
            now, tick = self.clock(), self.monotonic()
            state = self.settled(now, tick)
            record = state['active'].get(id)
            if record and record['status'] == 'expired':
                return self.snapshot(record, now, tick, id)
            if not self.lease or self.lease['id'] != id or self.lease['owner'] != owner:
                raise ValueError('请在本题编辑页同步计时后再运行。')
            if submit:
                self.pause(state, tick)
                self.editor = None
                self.checking[id] = record['attempt']
            return self.snapshot(record, now, tick, id)

    def finish(self, id, attempt, passed=False):
        with self.guard:
            if self.checking.get(id) == attempt:
                self.checking.pop(id, None)
            now, tick = self.clock(), self.monotonic()
            state = self.settled(now, tick)
            record = state['active'][id]
            if record['attempt'] == attempt and passed and record['status'] == 'active':
                record.update(status='passed', deadline=now)
                self.save(state)
            return self.snapshot(record, now, tick, id)

    def stop(self):
        with self.guard:
            now, tick = self.clock(), self.monotonic()
            self.pause(self.settled(now, tick), tick)
            self.editor = None

    def review_blocked(self):
        with self.guard:
            self.settled(self.clock(), self.monotonic())
            return bool(self.lease or self.checking)

    def summary(self):
        with self.guard:
            now, tick = self.clock(), self.monotonic()
            return [dict(record, serverNow=now, running=False, checking=False)
                    for record in self.settled(now, tick)['expired']]
