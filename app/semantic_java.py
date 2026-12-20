"""JDK 21 single-file analysis. No project classpath or annotation processors."""
import atexit
import base64
import os
from pathlib import Path
import subprocess
import tempfile
import threading

_JAR = Path(__file__).resolve().with_name('semantic.jar')
def _discover():
    if os.name == 'nt':
        homes = [Path.home()/'AppData/Local/Zhixing/toolchains']
        pf = Path(os.environ.get('ProgramFiles',r'C:\Program Files'))
        homes.extend([pf/'Amazon Corretto',pf/'Java',pf/'Eclipse Adoptium'])
        for root in homes:
            for java in sorted(root.glob('jdk*/bin/java.exe'), reverse=True):
                if java.is_absolute() and java.is_file() and java.with_name('javac.exe').is_file():
                    return java.resolve()
    elif Path('/usr/bin/java').is_file():
        return Path('/usr/bin/java').resolve()

_java = _discover()
_lock = threading.Lock()
_process = _temp = None

def available():
    return {'java':bool(_java and _JAR.is_file())}

def _stop():
    global _process, _temp
    if _process is not None:
        _process.kill()
        _process.wait()
        _process.stdin.close()
        _process.stdout.close()
        _process = None
    if _temp:
        _temp.cleanup()
        _temp = None

def close():
    with _lock:
        _stop()

atexit.register(close)

def _request(payload):
    global _process, _temp
    with _lock:
        try:
            if _process is None or _process.poll() is not None:
                _stop()
                _temp = tempfile.TemporaryDirectory(prefix='zx-jdk-')
                env = {k:v for k,v in os.environ.items() if k.upper() in
                       ('SYSTEMROOT','WINDIR','TEMP','TMP','LANG','LC_ALL')}
                _process = subprocess.Popen([str(_java),'-Xmx192m','-XX:TieredStopAtLevel=1',
                    '-Dfile.encoding=UTF-8','-cp',str(_JAR),'Semantic'],cwd=_temp.name,env=env,
                    stdin=subprocess.PIPE,stdout=subprocess.PIPE,stderr=subprocess.DEVNULL,
                    creationflags=getattr(subprocess,'CREATE_NO_WINDOW',0))
            timer = threading.Timer(6,_process.kill)
            timer.daemon = True
            timer.start()
            try:
                _process.stdin.write(payload)
                _process.stdin.flush()
                lines = []
                size = 0
                while True:
                    line = _process.stdout.readline(524289)
                    size += len(line)
                    if not line or size > 524288 or line.strip()==b'E':
                        raise OSError('analysis failed')
                    if line.strip()==b'.':
                        return lines
                    lines.append(line.decode('ascii').strip().split(' '))
            finally:
                timer.cancel()
        except Exception:
            _stop()
            raise

def _decode(data):
    return base64.b64decode(data).decode('utf8')

def query(data):
    code = data.get('code')
    op = data.get('op','assist')
    if op == 'diagnostics':
        return {'diagnostics': []}
    mode = {'assist':'C','definition':'H','hover':'H'}.get(op)
    if not mode or not isinstance(code,str) or len(code)>120000 or not available()['java']:
        return {'unavailable':True}
    try:
        raw = code.encode('utf-16-le')
        at = data.get('at',0)
        if 'at' not in data and 'line' in data:
            rows = code.split('\n')
            line,col = data['line'],data['column']
            if not 0<=line<len(rows) or not 0<=col<=len(rows[line].encode('utf-16-le'))//2:
                return {'unavailable':True}
            at = sum(len(r.encode('utf-16-le'))//2+1 for r in rows[:line])+col
        if type(at)!=int or not 0<=at<=len(raw)//2:
            return {'unavailable':True}
        raw[:at*2].decode('utf-16-le')
        def loc(start,end):
            prefix = raw[:int(start)*2].decode('utf-16-le')
            return dict(line=prefix.count('\n')+1,column=len(prefix.rsplit('\n',1)[-1].encode('utf-16-le'))//2+1,
                        length=max(1,int(end)-int(start)))
        result = {'items':[]} if mode=='C' else {}
        rows = _request(f'{mode} {at} '.encode()+base64.b64encode(code.encode())+b'\n')
        for tag,*parts in rows:
            if tag=='R':
                span = dict(start=int(parts[0]),end=int(parts[1]))
            elif tag=='I':
                name = _decode(parts[0])
                result['items'].append(dict(name=name,insertText=name,range=span,detail=_decode(parts[2]),
                                            tag={'method':'方法','type':'类型','variable':'变量','field':'字段'}[parts[1]]))
            elif tag=='S':
                sig=result.setdefault('signature',dict(labels=[],active=0,n=int(parts[0])))
                label=_decode(parts[1])
                if label not in sig['labels']:
                    sig['labels'].append(label)
            elif tag=='H':
                result['hover']=_decode(parts[0])
            elif tag=='D':
                result['definition']=loc(*parts)
        if mode=='C':
            # Keep local symbols first. Prefer concise type names within a scope.
            result['items'].sort(key=lambda x: (x['tag']=='类型',len(x['name'])))
        return result
    except (OSError, ValueError, TypeError, KeyError, subprocess.SubprocessError):
        return {'unavailable':True}
