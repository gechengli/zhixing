"""Single-file static analysis. Only the trusted application selects runtimes."""
import atexit
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import threading

_ROOT = Path(__file__).resolve().parent
if os.name == 'nt':
    import runner
    _node = runner.tools_for(None).get('js')
    _python = Path(sys.executable).with_name('python.exe')
else:
    _node = shutil.which('node')
    _python = Path(sys.executable)

def available():
    lib = _ROOT/'semantic_vendor'
    return dict(py=_python.is_file() and (lib/'jedi/__init__.py').is_file() and (lib/'parso/__init__.py').is_file(),
                js=bool(_node and Path(_node).is_absolute() and (lib/'ts/lib/typescript.js').is_file()))

class Worker:
    def __init__(self, argv):
        self.lock = threading.Lock()
        self.argv = argv
        self.proc = self.temp = None

    def stop(self):
        if self.proc:
            self.proc.kill()
            self.proc.wait()
            self.proc.stdin.close()
            self.proc.stdout.close()
            self.proc = None
        if self.temp:
            self.temp.cleanup()
            self.temp = None

    def request(self, data):
        with self.lock:
            try:
                if not self.proc or self.proc.poll() is not None:
                    self.stop()
                    self.temp = tempfile.TemporaryDirectory(prefix='zx-sem-')
                    env = {k:v for k,v in os.environ.items() if k.upper() in
                           ('SYSTEMROOT','WINDIR','LANG','LC_ALL','TEMP','TMP')}
                    if os.name == 'nt':
                        # Parso resolves its default cache during import; use only this worker's directory.
                        env['USERPROFILE'] = self.temp.name
                        env['LOCALAPPDATA'] = self.temp.name
                    self.proc = subprocess.Popen(self.argv, cwd=self.temp.name, env=env,
                        stdin=subprocess.PIPE,stdout=subprocess.PIPE,stderr=subprocess.DEVNULL,
                        creationflags=getattr(subprocess,'CREATE_NO_WINDOW',0))
                timer = threading.Timer(8, self.proc.kill)
                timer.daemon = True
                timer.start()
                try:
                    self.proc.stdin.write(json.dumps(data).encode()+b'\n')
                    self.proc.stdin.flush()
                    return json.loads(self.proc.stdout.readline(2000000))
                finally:
                    timer.cancel()
            except Exception:
                self.stop()
                raise

_workers = {'py':Worker([_python,'-IB',_ROOT/'pyjs_worker.py']),
            'js':Worker([_node,'--max-old-space-size=256',_ROOT/'pyjs_worker.cjs'])}

@atexit.register
def close():
    for w in _workers.values():
        with w.lock:
            w.stop()

def query(data):
    fail = {'unavailable':True}
    try:
        lang = data['lang']
        code = data['code']
        op = data.get('op','assist')
        if (not isinstance(code,str) or len(code)>120000 or not available().get(lang)
                or op not in ('assist','complete','signature','hover','definition')):
            return fail
        rows = code.split('\n')
        offsets = [0]
        for row in rows:
            offsets.append(offsets[-1]+len(row.encode('utf-16-le'))//2+1)
        if 'at' in data:
            at = data['at']
            if type(at)!=int or not 0<=at<offsets[-1]:
                return fail
            import bisect
            line = bisect.bisect_right(offsets,at)-1
            column = at-offsets[line]
        else:
            line,column = data['line'],data['column']
        if type(line)!=int or type(column)!=int or not 0<=line<len(rows) or not 0<=column<offsets[line+1]-offsets[line]:
            return fail
        rows[line].encode('utf-16-le')[:2*column].decode('utf-16-le')
        def absolute(p):
            return offsets[p['line']]+p['character']
        result = {}
        for action in (('complete','signature') if op=='assist' else (op,)):
            response = _workers[lang].request(dict(op=action,code=code,line=line,column=column))
            if not response.get('ok'):
                continue
            if response.get('suppressed'):
                return dict(items=[], suppressed=True)
            if action=='complete':
                result['items']=[]
                for item in response['items']:
                    span = {k:absolute(v) for k,v in item['range'].items()}
                    tag = {'method':'方法','function':'函数','class':'类','property':'属性','keyword':'关键字',
                           'statement':'变量','param':'参数','parameter':'参数','const':'常量',
                           'let':'变量','var':'变量','module':'模块'}.get(item['kind'],'成员')
                    result['items'].append(dict(name=item['label'],insertText=item['insertText'],
                                                 range=span,detail=item['detail'],tag=tag))
            elif action=='signature' and response.get('signature'):
                s=response['signature']
                result['signature']=dict(labels=[s['label']],active=0,n=s['activeParameter']+1)
            elif action=='hover' and response.get('hover'):
                result['hover']=response['hover']['contents']
            elif action=='definition' and response.get('definition'):
                d=response['definition']
                result['definition']=dict(line=d['start']['line']+1,column=d['start']['character']+1,
                                          length=absolute(d['end'])-absolute(d['start']))
        return result
    except (ValueError,TypeError,KeyError,IndexError,OSError,subprocess.SubprocessError):
        return fail
