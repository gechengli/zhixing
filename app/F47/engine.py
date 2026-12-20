"""Server-owned, independent mock exam state. One local learner, one service process."""
import json,os,secrets,tempfile,threading,time
from copy import deepcopy
from pathlib import Path
ROOT=Path(__file__).resolve().parent
LIMIT=7200000

def read(path):
    return json.loads(path.read_text(encoding='utf-8'))

def persist(path,s):
    with tempfile.NamedTemporaryFile(dir=path.parent,delete=False) as f:
        f.write(json.dumps(s,ensure_ascii=False,separators=(',',':')).encode())
        f.flush()
        os.fsync(f.fileno())
    try:os.replace(f.name,path)
    finally:Path(f.name).unlink(missing_ok=True)

class Exam:
    def __init__(self,home,tool,clock=lambda:time.time_ns()//1000000):
        self.home=Path(home)/'mock47'
        self.home.mkdir(exist_ok=True,parents=True)
        self.path=self.home/'current.json'
        self.lock=threading.RLock()
        self.tool,self.clock=tool,clock
        self.index=read(ROOT/'papers'/'list.json')
        self.papers={p['id']:read(ROOT/'papers'/(p['id']+'.json')) for p in self.index}
        self.state=read(self.path) if self.path.exists() else None
        self.normal=0
        self.worker=None
        self.error=False
        self.high=0
        if self.state:
            s=self.state
            if s['paper'] not in self.papers or s['status'] not in ('active','sealed','graded') or s['deadline']-s['started']!=LIMIT:
                raise ValueError('异常模拟进度')
            self.high=s['savedAt']

    def commit(self,s):
        persist(self.path,s)
        self.state=s

    def tick(self):
        self.high=now=max(self.high,self.clock())
        s=self.state
        if s and s['status']=='active' and now>=s['deadline']:
            self.seal(s,'timeout',s['deadline'])
        return now

    def seal(self,s,reason,now):
        self.commit(dict(s,status='sealed',submittedAt=now,savedAt=now,reason=reason))
        self.schedule()

    def schedule(self):
        if self.worker and self.worker.is_alive():return
        self.error=False
        self.worker=threading.Thread(target=self.grade,args=(self.state,),daemon=False)
        self.worker.start()

    def grade(self,s):
        try:
            from .grading import evaluate
            result=evaluate(self.papers[s['paper']],s,self.tool)
            with self.lock:
                if self.state is s:
                    summary={k:s[k] for k in ('attempt','paper','submittedAt','reason')}
                    persist(self.home/('score-'+s['attempt']+'.json'),dict(summary,score=result['score']))
                    self.commit(dict(s,status='graded',result=result))
        except OSError as ex:
            with self.lock:self.error=str(ex)
        except Exception:
            with self.lock:self.error=True

    def poll(self):
        with self.lock:
            self.tick()
            return bool(self.state and self.state['status'] in ('active','sealed'))

    def watch(self):
        while True:
            time.sleep(.5)
            try:self.poll()
            except Exception:self.error=True

    def view(self,now,full=True):
        s=self.state
        if not s:return dict(status='idle',serverNow=now)
        keys=['attempt','paper','status','deadline','rev','started','reason','submittedAt']
        if full:keys+=['answers','marks','pos']
        if s['status']=='graded' and full:keys+=['result']
        v={k:deepcopy(s[k]) for k in keys if k in s}
        if full:v['sheet']=deepcopy(self.papers[s['paper']])
        if s['status']=='sealed':
            v['retry']=bool(self.error or self.worker is None)
            if isinstance(self.error,str):v['gradingError']=self.error
        return dict(v,serverNow=now)

    def checked(self,s,data):
        qmap={q['id']:q['type'] for q in self.papers[s['paper']]['questions']}
        pos,marks,answers=data.get('pos'),data.get('marks'),data.get('answers')
        valid=(type(pos) is int and 0<=pos<26 and type(marks) is list and len(marks)<=26
               and all(type(m) is str and m in qmap for m in marks) and len(set(marks))==len(marks)
               and type(answers) is dict and answers.keys()<=qmap.keys())
        if not valid:raise ValueError('答题卡无效')
        for k,v in answers.items():
            t=qmap[k]
            if t=='选':valid=type(v) is str and v in ('','A','B','C','D')
            elif t=='填':valid=type(v) is list and len(v)==2 and all(type(a) is str and len(a)<=160 for a in v)
            else:valid=type(v) is str and len(v.encode())<=131072
            if not valid:raise ValueError('请检查答案格式或代码长度。每题代码最多 128 KiB。')
        return dict(s,pos=pos,marks=deepcopy(marks),answers=deepcopy(answers),rev=s['rev']+1)

    def request(self,data):
        with self.lock:return self._request(data)

    def _request(self,data):
        now=self.tick()
        s=self.state
        op=data.get('op')
        blocked=s and s['status']!='graded'
        if op=='status':return self.view(now)
        if op=='list':
            if blocked:return self.view(now)
            scores=sorted([read(p) for p in self.home.glob('score-*.json')],key=lambda x:-x['submittedAt'])
            return dict(status='list',papers=deepcopy(self.index),scores=scores[:30],compiler=bool(self.tool[0]))
        if op=='start':
            if blocked or self.normal:raise ValueError('请先结束当前任务。')
            pid=data.get('paper')
            if type(pid) is not str or pid not in self.papers:raise ValueError('试卷无效')
            if not self.tool[0]:raise ValueError('未检测到 C 编译器，暂不能开始整卷。')
            self.commit(dict(paper=pid,attempt=secrets.token_hex(16),rev=0,started=now,savedAt=now,
                             deadline=now+LIMIT,status='active',answers={},marks=[],pos=0))
            return self.view(now)
        if not s or s['attempt']!=data.get('attempt'):raise ValueError('场次已变，请刷新。')
        if op=='retry' and s['status']=='sealed' and (self.error or self.worker is None):
            self.schedule()
            return self.view(now)
        if op not in ('save','submit'):raise ValueError('操作无效')
        if s['status']!='active':return self.view(now)
        if type(data.get('rev')) is not int or s['rev']!=data['rev']:raise ValueError('另一窗口已更新本卷，请刷新后继续。')
        new=self.checked(s,data)
        now=self.tick()
        if self.state is not s:return self.view(now)
        if op=='submit':self.seal(new,'manual',now)
        else:self.commit(dict(new,savedAt=now))
        return self.view(now,full=op=='submit')

    def dispatch(self,regular,data):
        if data.get('action')=='mock47':return self.request(data)
        with self.lock:
            if self.poll():raise ValueError('整卷期间仅开放模拟考试。')
            self.normal+=1
        try:return regular(data)
        finally:
            with self.lock:self.normal-=1
