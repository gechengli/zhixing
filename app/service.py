import sys, os, webbrowser, json, secrets, hashlib, threading, tempfile, subprocess
from pathlib import Path
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
BASE=Path(__file__).resolve().parent
sys.path.insert(0,str(BASE))
import updates
import oracle, runner, semantic, exam_timer, wrong_review
try:
    import ai_review
except ImportError:
    ai_review=None

HOME=BASE.parent/'workspace'
HTML=(BASE/'index.html').read_bytes()
import bank
DB_ERROR=''
try:
    QUESTIONS,LIB=bank.catalogue()
except Exception as ex:
    QUESTIONS,LIB={},{}
    DB_ERROR='请检查题库文件。原进度未更改。'+str(ex)
SECRET=secrets.token_hex(32)
LOCK=threading.Lock()
BUSY=threading.Lock()
REVIEW_BUSY=threading.Lock()
# Only a live ordinary IDE request may own a progress entry. No history,
# no code, labels, scores, outputs or per-case judgements.
JUDGE_PROGRESS={}
JUDGE_LOCK=threading.Lock()

def progress_key(data):
    key=data.get('progressId')
    if type(key)!=str or len(key)!=32 or any(c not in '0123456789abcdef' for c in key):
        raise ValueError('无效的评测进度标识。')
    return key

MAX=8*1024*1024
TOOL=(None,{})
LANGUAGES={}
def digest(raw):return hashlib.sha256(raw).hexdigest()
def readfile(path,limit):
    if not path.is_file():return b''
    if path.is_symlink() or path.stat().st_size>limit:raise ValueError('工作区文件异常或超过大小限制。')
    return path.read_bytes()
def atomic(path,raw):
    with tempfile.NamedTemporaryFile(dir=HOME,delete=False) as f:
        f.write(raw)
        f.flush()
        os.fsync(f.fileno())
    try:os.replace(f.name,path)
    finally:Path(f.name).unlink(missing_ok=True)
TIMERS=exam_timer.ExamTimers(HOME,readfile,atomic)

UPDATES=updates.Updates(HOME,atomic)

def route(data):
    global QUESTIONS,LIB
    act=data['action']
    if DB_ERROR and act!='quit':raise ValueError(DB_ERROR)
    if act in ('updatePrefs','updateAuto','updateLater','updateCheck','updateDownload'):
        return UPDATES.handle(act,data)
    if act in ('bankExport','bankPreview','bankUpdate'):
        with LOCK:
            name=data['name']
            if name not in bank.FILES:raise ValueError('无效的题库名。')
            if act=='bankExport':return dict(rows=bank.read(name+'.json'))
            try:
                source=bank.ROOT/(name+'.json')
                before=source.read_bytes()
                db,display,info,values=bank.merge(name,data['rows'])
                raw=json.dumps(values,ensure_ascii=False,indent=2,allow_nan=False).encode()
                info['tag']=digest(before+b'_'+raw)
            except Exception as ex:raise ValueError('校验未通过，未写入。'+str(ex)) from ex
            if act=='bankPreview':return info
            if info['tag']!=data.get('tag') or source.read_bytes()!=before:raise ValueError('题库或预览有变，请重新预览。')
            if BUSY.locked():raise ValueError('请等待本次评测结束。')
            if source.is_symlink() or bank.ROOT.is_symlink():raise ValueError('请使用普通的本地题库文件夹。')
            atomic(HOME/(name+'-上次更新前.json'),before)
            atomic(source,raw)
            QUESTIONS,LIB=db,display
            return dict(**info,catalog=LIB)

    if act in ('load','save'):
        with LOCK:
            path=HOME/'progress.json'
            old=readfile(path,MAX)
            if act=='load':
                timerError = None
                try: expiredTimers=TIMERS.summary()
                except (ValueError,OSError,KeyError,TypeError):
                    expiredTimers=[]
                    timerError='编程计时记录无法读取；原做题记录未改动。'
                return dict(expiredTimers=expiredTimers,timerError=timerError,semantic=semantic.available(),catalog=LIB,text=old.decode('utf-8-sig'),rev=digest(old),languages={lang:bool(LANGUAGES.get(lang)) for lang in runner.LANGS},compiler=Path(TOOL[0]).name if TOOL[0] else '')
            if data['rev']!=digest(old):raise ValueError('另一页面已更新进度。请导出当前备份后刷新。')
            raw=json.dumps(data['state'],ensure_ascii=False,separators=(',',':')).encode()
            if len(raw)>MAX:raise ValueError('记录超过 8 MiB，请导出备份。')
            atomic(path,raw)
            return dict(rev=digest(raw))
    if act=='quit':
        if BUSY.locked():raise ValueError('请等待本次运行结束。')
        try:TIMERS.stop()
        except (OSError,ValueError):pass
        threading.Thread(target=server.shutdown,daemon=True).start()
        return dict(done=True)
    if act=='semantic':return semantic.query(data)
    if act=='timer':
        if data.keys()-{'action','id','op','owner','seq'} or data.get('id') not in QUESTIONS:
            raise ValueError('无效的编程题计时请求。')
        return TIMERS.request(data['id'],data['op'],data.get('owner'),data.get('seq'))
    if act=='judgeProgress':
        key=progress_key(data)
        with JUDGE_LOCK:
            return dict(progress=JUDGE_PROGRESS.get(key))
    if act not in ('inspect','sample','submit','custom'):
        raise ValueError('无此操作')
    q=QUESTIONS[data['id']]
    k=q['k']
    path=HOME/('P%02d.c'%k)
    if act=='inspect':
        with LOCK:
            old=readfile(path,131072)
            return dict(code=old.decode('utf-8-sig'),exists=path.exists(),name=path.name)
    if not BUSY.acquire(False):raise ValueError('另一个评测正在运行。')
    timer=None
    key=None
    try:
        seed=data['seed']
        if type(seed)!=int or not 0<=seed<=4294967295:raise ValueError('种子必须是 0 至 4294967295 的整数。')
        custom=data.get('stdin','')
        if len(custom.encode())>32768:raise ValueError('自测输入不能超过 32 KiB。')
        code=data['code']

        lang=data.get('lang','c')
        if lang not in runner.LANGS:raise ValueError('不支持的语言。')
        tool=(LANGUAGES.get(lang),TOOL[1] if lang in ('c','cpp') else os.environ.copy())
        samples=q['io']
        if act=='sample' and 'sampleIndex' in data:
            index=data['sampleIndex']
            if type(index)!=int or not 0<=index<len(samples):
                raise ValueError('样例编号无效。')
            samples=[samples[index]]
        active=TIMERS.begin(data['id'],data.get('timerOwner'),submit=(act=='submit'))
        if active['status']=='expired':
            return dict(timedOut=True,timer=active)
        if active['status']=='passed':
            raise ValueError('这一轮已通过；重新计时后可再次运行。')
        timer=active
        tests=bank.cases(q,samples,seed,act,custom)
        def notify(snapshot):
            with JUDGE_LOCK:
                JUDGE_PROGRESS[key]=snapshot
        if 'progressId' in data:
            key=progress_key(data)
        res=runner.judge(tool,code,k,tests,act,seed,lambda k,x,out,y:oracle.clean(out)==y,lang,progress=notify if key else None)
        res['code']=code
        res['timer']=TIMERS.finish(data['id'],timer['attempt'],passed=(act=='submit' and res['status'] in ('AC','匹配')))
        timer=None
        return res
    finally:
        try:
            if timer and act=='submit':
                TIMERS.finish(data['id'],timer['attempt'])
        finally:
            if key:
                with JUDGE_LOCK:
                    JUDGE_PROGRESS.pop(key,None)
            BUSY.release()

class Service(ThreadingHTTPServer):
    daemon_threads=False
    allow_reuse_address=False
    def get_request(self):
        conn,addr=super().get_request()
        conn.settimeout(8)
        return conn,addr

class Handler(BaseHTTPRequestHandler):
    def log_message(self,*args):pass
    def reply(self,val,code=200):
        html=isinstance(val,bytes)
        raw=val if html else json.dumps(val,ensure_ascii=False).encode()
        self.send_response(code)
        self.send_header('Content-Type',('text/html' if html else 'application/json')+'; charset=utf-8')
        self.send_header('Content-Length',str(len(raw)))
        self.send_header('Cache-Control','no-store')
        self.send_header('Referrer-Policy','no-referrer')
        self.send_header('X-Frame-Options','DENY')
        self.send_header('X-Content-Type-Options','nosniff')
        self.send_header('Cross-Origin-Resource-Policy','same-origin')
        self.send_header('Content-Security-Policy',"default-src 'none'; connect-src 'self'; script-src 'unsafe-inline'; style-src 'unsafe-inline'; img-src data:; frame-ancestors 'none'; form-action 'none'; base-uri 'none'")
        self.end_headers()
        try:self.wfile.write(raw)
        except OSError:pass
    def valid_host(self):
        return self.client_address[0]=='127.0.0.1' and self.headers.get_all('Host')==[HOST]
    def do_GET(self):
        if self.path!='/' or not self.valid_host():return self.reply({},403)
        self.reply(HTML)
    def do_POST(self):
        h=self.headers
        if not (self.valid_host() and self.path=='/api' and h.get_all('Origin')==['http://'+HOST] and
            h.get('Sec-Fetch-Site','same-origin')=='same-origin' and h.get_content_type()=='application/json' and
            secrets.compare_digest(h.get('X-Session','').encode(),SECRET.encode()) and not h.get('Transfer-Encoding')):
            return self.reply({},403)
        try:
            n=int(h.get('Content-Length','-1'))
            if not 0<n<=MAX:return self.reply({'error':'请求过大或长度不符'},413)
            body=json.loads(self.rfile.read(n))
            result=route(body)
        except UnicodeError:return self.reply({'error':'请将文件保存为 UTF-8 编码。'},400)
        except (ValueError,OSError,subprocess.SubprocessError) as e:return self.reply({'error':str(e)},400)
        except Exception:return self.reply({'error':'操作失败，未判分。请检查本地工作区和编译器。'},400)
        self.reply(result)

if __name__=='__main__':
    HOME.mkdir(exist_ok=True)
    if HOME.is_symlink():raise RuntimeError('请使用普通本地目录。')
    if sys.stdout:print('正在检测 C 编译器，请稍候…',flush=True)
    TOOL=runner.compiler()
    semantic.TOOL_ENV=TOOL[1] or {}
    semantic.COMPILER=TOOL[0]
    LANGUAGES=runner.tools_for(TOOL[0])
    import desktop_integration
    desktop=desktop_integration.Desktop(sys.modules[__name__])
    desktop.install()
    with Service(('127.0.0.1',0),Handler) as server:
        HOST='127.0.0.1:'+str(server.server_port)
        url='http://'+HOST+'/#'+SECRET
        if '--no-browser' in sys.argv:
            print(url,flush=True)
        elif os.name=='nt':
            os.startfile(url)
        else:webbrowser.open(url)
        try:server.serve_forever(poll_interval=.2)
        except KeyboardInterrupt:pass
        finally:
            try:TIMERS.stop()
            except (OSError,ValueError):pass
            desktop.close()
            semantic.close()
            runner.close()
            if desktop.quitting:
                UPDATES.finish(desktop.skip_install or desktop.skip_update()
                               or desktop.worker is not None and desktop.worker.is_alive())
