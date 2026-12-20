"""Durable local coding-session clock. Program execution limits are separate."""
import json
import secrets
import threading
import time

LIMIT_MS = 20 * 60 * 1000
MAX_BYTES = 1 << 20
MAX_EXPIRED = 1024


def wall_ms():
    return time.time_ns() // 1_000_000


class ExamTimers:
    def __init__(self, home, read, write, clock=wall_ms):
        self.path = home/'coding-timers.json'
        self.read, self.write, self.clock = read, write, clock
        self.guard = threading.Lock()
        self.checking = {}

    def store(self):
        raw = self.read(self.path, MAX_BYTES)
        if not raw:
            return {'active': {}, 'expired': []}
        state = json.loads(raw)
        if not isinstance(state,dict) or not isinstance(state.get('active'),dict) or not isinstance(state.get('expired'),list):
            raise ValueError('编程计时记录无法读取；原做题记录未改动。')
        return state

    def save(self,state):
        raw = json.dumps(state,ensure_ascii=False,separators=(',',':')).encode()
        if len(raw)>MAX_BYTES:
            raise ValueError('编程计时记录超出大小限制。')
        self.write(self.path,raw)

    def snapshot(self,record,now):
        return dict(record,serverNow=now,checking=self.checking.get(record['id'])==record['attempt'])

    def expire(self,state,record,now):
        if record and record['status']=='active' and now>=record['deadline'] and self.checking.get(record['id'])!=record['attempt']:
            record['status']='expired'
            state['expired'] = (state['expired']+[dict(record)])[-MAX_EXPIRED:]
            return True
        return False

    def fresh(self,id,now):
        return dict(id=id,attempt=secrets.token_hex(12),deadline=now+LIMIT_MS,status='active')

    def request(self,id,op):
        if op not in ('start','status','retry'):
            raise ValueError('不支持的计时操作。')
        with self.guard:
            now,state=self.clock(),self.store()
            record=state['active'].get(id)
            changed=self.expire(state,record,now)
            if not record or (op=='retry' and record['status'] in ('expired','passed')):
                if op!='status':
                    record=state['active'][id]=self.fresh(id,now)
                    changed=True
            if changed:self.save(state)
            return self.snapshot(record,now) if record else dict(id=id,attempt=None,deadline=None,serverNow=now,status='inactive',checking=False)

    def begin(self,id,submit=False):
        """The server, not the browser clock, is the gate for judging."""
        with self.guard:
            now,state=self.clock(),self.store()
            record=state['active'].get(id)
            if not record:
                record=state['active'][id]=self.fresh(id,now)
                self.save(state)
            elif self.expire(state,record,now):
                self.save(state)
            if record['status']=='active' and submit:
                self.checking[id]=record['attempt']
            return self.snapshot(record,now)

    def finish(self,id,attempt,passed=False):
        with self.guard:
            if self.checking.get(id)==attempt:self.checking.pop(id,None)
            now,state=self.clock(),self.store()
            record=state['active'].get(id)
            if not record:
                raise ValueError('编程计时记录不存在。')
            changed=False
            if record['attempt']==attempt:
                if passed and record['status']=='active':
                    record['status']='passed'
                    changed=True
                else:
                    changed=self.expire(state,record,now)
            if changed:self.save(state)
            return self.snapshot(record,now)

    def review_blocked(self):
        with self.guard:
            now,state=self.clock(),self.store()
            changed=False
            for record in state['active'].values():
                changed=self.expire(state,record,now) or changed
            if changed:self.save(state)
            return any(record['status']=='active' for record in state['active'].values())

    def summary(self):
        with self.guard:
            now,state=self.clock(),self.store()
            changed=False
            for record in state['active'].values():
                changed=self.expire(state,record,now) or changed
            if changed:self.save(state)
            return [self.snapshot(record,now) for record in state['expired']]
