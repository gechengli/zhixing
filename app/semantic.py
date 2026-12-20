"""Private, local single-document LSP bridge. Never evaluate or link a draft."""
import os
import json
import queue
import re
import subprocess
import tempfile
import threading
import time
from pathlib import Path
from urllib.parse import unquote

try:
    import semantic_extra as extra
except Exception:
    extra = None


def discover():
    if os.name == 'nt':
        home = Path.home() / 'AppData/Local/Zhixing/toolchains/llvm/bin/clangd.exe'
        pf = Path(os.environ.get('ProgramFiles',r'C:\Program Files'))
        options = [home, pf/'LLVM/bin/clangd.exe']
        for year in ('18','2022'):
            for edition in ('Community','Professional','Enterprise','BuildTools'):
                options.append(pf/'Microsoft Visual Studio'/year/edition/'VC/Tools/Llvm/x64/bin/clangd.exe')
    else:
        options = [Path(p) for p in ('/usr/bin/clangd','/usr/local/bin/clangd','/opt/homebrew/opt/llvm/bin/clangd','/usr/local/swift/usr/bin/clangd')]
        options += [Path('/usr/bin/clangd-'+str(i)) for i in range(24,13,-1)]
    for f in options:
        if f.is_absolute() and f.is_file() and os.access(f,os.X_OK):
            return f.resolve()
    return None


EXE = discover()
TOOL_ENV = {}
_lock = threading.Lock()
_client = None
_retry = 0


def available():
    result = {'cpp':bool(EXE),'c':bool(EXE)}
    if extra:
        try:
            flags = extra.available()
            result.update({k:bool(flags.get(k)) for k in ('py','java','js')})
        except Exception:
            pass
    return result


def position(code, at):
    prefix = code.encode('utf-16-le')
    if type(at) is not int or not 0 <= at <= len(prefix)//2:
        raise ValueError('光标超出代码范围。')
    prefix = prefix[:at*2].decode('utf-16-le')
    return dict(line=prefix.count('\n'),character=len(prefix.rsplit('\n',1)[-1].encode('utf-16-le'))//2)


def same_uri(a,b):
    # clangd may escape the Windows drive colon or lowercase its letter.
    return bool(a and b and os.path.normcase(unquote(a))==os.path.normcase(unquote(b)))


def location(r):
    start, end = r['start'], r['end']
    length = end['character']-start['character'] if end['line']==start['line'] else 1
    return dict(line=start['line']+1,column=start['character']+1,length=max(length,1))


class Offsets:
    def __init__(self, code):
        self.rows = [line.encode('utf-16-le') for line in code.split('\n')]
        self.starts = [0]
        for row in self.rows:
            self.starts.append(self.starts[-1]+len(row)//2+1)

    def point(self, pos):
        line, char = pos['line'], pos['character']
        if type(line) is not int or type(char) is not int:
            raise ValueError('invalid text position')
        if not 0 <= line < len(self.rows) or not 0 <= char <= len(self.rows[line])//2:
            raise ValueError('text position outside snapshot')
        self.rows[line][:char*2].decode('utf-16-le')
        return self.starts[line]+char

    def span(self, r):
        start, end = self.point(r['start']), self.point(r['end'])
        if start > end:
            raise ValueError('reversed edit')
        return start, end


def read_messages(pipe, inbox):
    try:
        while True:
            size = 0
            while True:
                line = pipe.readline(4096)
                if not line:
                    return
                if not line.strip():
                    break
                if line.lower().startswith(b'content-length:'):
                    size = int(line.split(b':')[1])
            if not 0 < size <= 8*1024*1024:
                return
            msg = json.loads(pipe.read(size))
            if 'id' in msg or msg.get('method')=='textDocument/publishDiagnostics':
                inbox.put_nowait(msg)
    except (ValueError,OSError,queue.Full):
        pass
    finally:
        try:
            inbox.put_nowait(None)
        except queue.Full:
            pass


class Client:
    def __init__(self):
        self.tmp = tempfile.TemporaryDirectory(prefix='zx_lsp_',ignore_cleanup_errors=True)
        self.root = Path(self.tmp.name).resolve()
        self.proc = None
        self.events = queue.Queue(96)
        self.serial = self.version = 0
        self.uri = None
        self.documents = {}
        self.expires = time.monotonic()+13
        try:
            self.start()
        except Exception:
            self.close()
            raise

    def start(self):
        wd = str(self.root)
        source = TOOL_ENV if TOOL_ENV else os.environ
        env = {k.upper():v for k,v in source.items() if k.upper() in
               ('SYSTEMROOT','WINDIR','PROGRAMFILES','PROGRAMFILES(X86)','SYSTEMDRIVE','LD_LIBRARY_PATH','LANG')}
        env.update(HOME=wd,USERPROFILE=wd,TEMP=wd,TMP=wd,TMPDIR=wd,XDG_CACHE_HOME=wd,
                   XDG_CONFIG_HOME=wd,APPDATA=wd,LOCALAPPDATA=wd)
        env['PATH'] = str(EXE.parent)+os.pathsep+(str(Path(env.get('SYSTEMROOT',r'C:\Windows'))/'System32') if os.name=='nt' else '/usr/bin:/bin')
        if os.name=='nt':
            for key in ('INCLUDE','VCTOOLSINSTALLDIR','VCINSTALLDIR','WINDOWSSDKDIR','WINDOWSSDKVERSION','UNIVERSALCRTSDKDIR','UCRTVERSION','VSINSTALLDIR'):
                if source.get(key):env[key]=source[key]
        # The compilation database and driver names are fixed here, never from the page.
        commands = []
        for ext,std in (('c','c11'),('cpp','c++17')):
            file = self.root/('main.'+ext)
            file.touch()
            driver = EXE.with_name(('clang++' if ext=='cpp' else 'clang')+('.exe' if os.name=='nt' else ''))
            args = [str(driver),'-std='+std,'-fsyntax-only','-Wall','-ferror-limit=16']
            if os.name=='nt' and env.get('INCLUDE'):
                for folder in env['INCLUDE'].split(';'):
                    if folder and Path(folder).is_absolute():
                        args.extend(['-isystem',folder])
            commands.append(dict(directory=wd,file=str(file),arguments=args+[str(file)]))
        (self.root/'compile_commands.json').write_text(json.dumps(commands),encoding='utf-8')
        args = [str(EXE),'--enable-config=false','--compile-commands-dir='+wd,
                '--background-index=false','--pch-storage=memory','--header-insertion=never',
                '--completion-parse=always','--limit-results=64','--offset-encoding=utf-16','--log=error','-j=2']
        self.proc = subprocess.Popen(args,cwd=wd,env=env,stdin=subprocess.PIPE,stdout=subprocess.PIPE,
                                     stderr=subprocess.DEVNULL,creationflags=getattr(subprocess,'CREATE_NO_WINDOW',0))
        threading.Thread(target=read_messages,args=(self.proc.stdout,self.events),daemon=True).start()
        caps = dict(textDocument=dict(hover=dict(contentFormat=['plaintext']),
                    publishDiagnostics=dict(versionSupport=True),
                    completion=dict(completionItem=dict(snippetSupport=False)),
                    signatureHelp=dict(signatureInformation=dict(activeParameterSupport=True))))
        self.call('initialize',dict(processId=os.getpid(),rootUri=self.root.as_uri(),capabilities=caps))
        self.send('initialized',{})

    def close(self):
        if self.proc:
            try:
                if self.proc.poll() is None:
                    self.expires = time.monotonic()+1.2
                    self.call('shutdown',None)
                    self.send('exit',None)
                    self.proc.stdin.close()
                    self.proc.wait(timeout=1)
            except (EOFError,OSError,ValueError,queue.Empty,subprocess.TimeoutExpired):
                if self.proc.poll() is None:
                    self.proc.kill()
                    self.proc.wait(timeout=2)
            if not self.proc.stdin.closed:
                try:self.proc.stdin.close()
                except OSError:pass
            self.proc.stdout.close()
        self.tmp.cleanup()

    def send(self,method,params,**kw):
        payload = json.dumps(dict(jsonrpc='2.0',method=method,params=params,**kw),ensure_ascii=False).encode()
        self.proc.stdin.write(b'Content-Length: %d\r\n\r\n'%len(payload)+payload)
        self.proc.stdin.flush()

    def receive(self):
        msg = self.events.get(timeout=max(0,self.expires-time.monotonic()))
        if msg is None:
            raise EOFError
        if msg.get('method')=='textDocument/publishDiagnostics':
            p = msg['params']
            for uri,doc in self.documents.items():
                if same_uri(p.get('uri'),uri) and p.get('version')==doc['version']:
                    # AST readiness is internal. The exam editor receives no errors until run/submit.
                    doc['ready'] = True
                    break
        return msg

    def call(self,method,params):
        self.serial += 1
        self.send(method,params,id=self.serial)
        while True:
            msg = self.receive()
            if msg.get('id')==self.serial and 'method' not in msg:
                return msg.get('result')

    def sync(self,lang,code):
        uri = (self.root/('main.'+lang)).as_uri()
        self.uri = uri
        prev = self.documents.get(uri)
        if prev and prev['code']==code:
            return False
        self.version += 1
        doc = dict(uri=uri,version=self.version)
        directives = re.findall(r'^[ \t]*#.*$',code,re.M)
        self.documents[uri] = dict(version=self.version,code=code,directives=directives,ready=False)
        refreshed = not prev or directives!=prev['directives']
        if refreshed:
            if prev:
                self.send('textDocument/didClose',dict(textDocument=dict(uri=uri)))
            self.send('textDocument/didOpen',dict(textDocument=dict(**doc,text=code,languageId=lang)))
        else:
            self.send('textDocument/didChange',dict(textDocument=doc,contentChanges=[dict(text=code)],wantDiagnostics=True))
        return refreshed

    def query(self,lang,code,op,pos):
        self.expires = time.monotonic()+9
        refreshed = self.sync(lang,code)
        params = dict(textDocument=dict(uri=self.uri),position=pos)
        # Wait for this document version. Cold completion otherwise returns lexical guesses.
        while not self.documents[self.uri]['ready']:
            self.receive()
        if op=='hover':
            hover = self.call('textDocument/hover',params) or {}
            v = hover.get('contents','')
            if isinstance(v,dict):
                v = v.get('value','')
            return dict(hover=str(v).replace(str(self.root),'')[:1400])
        if op=='definition':
            results = self.call('textDocument/definition',params) or []
            for hit in results if isinstance(results,list) else [results]:
                if same_uri(hit.get('uri'),self.uri):
                    return dict(definition=location(hit['range']))
            return {}
        def candidates():
            result = self.call('textDocument/completion',params) or {}
            return result if isinstance(result,list) else result.get('items',[])
        items = candidates()
        # An open/reopened header preamble can trail the document diagnostics.
        # Retry qualified completion briefly only for this cold snapshot.
        if not items and refreshed:
            line = code.split('\n')[pos['line']].encode('utf-16-le')[:2*pos['character']].decode('utf-16-le')
            if re.search(r'(?:\.|->|::)\s*\w*$',line):
                for delay in (.04,.10,.20):
                    if time.monotonic()+delay>=self.expires:
                        break
                    time.sleep(delay)
                    items = candidates()
                    if items:
                        break
        out = {}
        offsets = Offsets(code)
        caret = offsets.point(pos)
        for x in items:
            name = (x.get('filterText') or x.get('insertText') or x.get('label','')).strip()
            if name.isidentifier() and name not in out:
                detail = (x.get('detail','')+' '+x.get('label','')).strip()
                entry = dict(name=name,detail=detail[:200],tag={2:'方法',3:'函数',5:'成员',6:'变量',7:'类',22:'结构体'}.get(x.get('kind'),'符号'))
                edit = x.get('textEdit') or {}
                if edit.get('newText')==name and 'range' in edit:
                    try:
                        start,end = offsets.span(edit['range'])
                        if start<=caret<=end and end-start<=len(name)+16:
                            entry.update(insertText=name,range=dict(start=start,end=end))
                    except (ValueError,KeyError,TypeError):
                        pass
                out[name] = entry
        response = dict(items=list(out.values()))
        if '(' in code:
            sig = self.call('textDocument/signatureHelp',params) or {}
            signatures = sig.get('signatures',[])
            if signatures:
                active = min(len(signatures)-1,max(0,sig.get('activeSignature') or 0))
                n = signatures[active].get('activeParameter',sig.get('activeParameter',0))
                base = max(0,active-7)
                response['signature'] = dict(labels=[a['label'][:320] for a in signatures[base:base+16]],
                                             active=active-base,n=max(0,n or 0)+1)
        return response


def query(data):
    global _client,_retry
    if set(data)!={'action','lang','op','code','at'} or data['op'] not in ('assist','definition','hover'):
        raise ValueError('不支持的语义请求。')
    code,lang = data['code'],data['lang']
    if type(code) is not str or len(code.encode())>65536 or '\0' in code:
        raise ValueError('语义分析限 64 KiB 文本。')
    pos = position(code,data['at'])
    if lang in ('py','js','java') and extra:
        return extra.query(data)
    if lang not in ('c','cpp') or not EXE or time.monotonic()<_retry:
        return dict(unavailable=True)
    if not _lock.acquire(timeout=1.5):
        return dict(busy=True)
    try:
        if not _client:
            _client = Client()
        return _client.query(lang,code,data['op'],pos)
    except Exception:
        _retry = time.monotonic()+15
        if _client:
            _client.close()
            _client = None
        return dict(unavailable=True)
    finally:
        _lock.release()


def close():
    global _client
    with _lock:
        if _client:
            _client.close()
            _client = None
    if extra:
        extra.close()

