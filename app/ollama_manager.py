"""Backend for the submitted-exam review panel. No I/O on import."""
import atexit
import hashlib
import http.client
import json
import os
from pathlib import Path
import socket
import subprocess
import urllib.error
import threading
import time
import urllib.request
from urllib.parse import urlsplit

HERE = Path(__file__).resolve().parent
ROOT = HERE.parent
VERSION = '0.40.24'
ARCHIVE_SHA = 'facd06d85ff7375a14e8f32a0b32295357a8325500090b7768ab3d3b05dbda7d'
EXE_SHA = '2740607a6d0898948e645f9fcef03c1c213371938c845fbfa2aad991a8459045'
DIGESTS = {'3b':'f72c60cabf6237b07f6e632b2c48d533cef25eda2efbd34bed21c5e9c01e6225',
           '7b':'dae161e27b0e90dd1856c8bb3209201fd6736d8eb66298e75ed87571486f4364'}
REGISTRY = 'https://registry.ollama.ai/v2/library/qwen2.5-coder/blobs/'
class ReviewError(ValueError):
    pass

def sha(path):
    with path.open('rb') as f:
        return hashlib.file_digest(f,'sha256').hexdigest()

def manifest(tier):
    if tier not in DIGESTS:
        raise ReviewError('请选择清单中的本地模型')
    data=(HERE/(tier+'.json')).read_bytes()
    if hashlib.sha256(data).hexdigest()!=DIGESTS[tier]:
        raise ReviewError('模型清单校验失败')
    return data

def layers(tier):
    m=json.loads(manifest(tier))
    return [m['config'],*m['layers']]

def cards():
    return [dict(id=t,name='qwen2.5-coder:'+t,recommended=t=='3b',quant='Q4_K_M',
                 bytes=sum(l['size'] for l in layers(t)),destination=str(ROOT/'models'),
                 license='Qwen Research License' if t=='3b' else 'Apache-2.0',
                 memory_estimate='约 3–4 GiB' if t=='3b' else '约 5.5–7 GiB',
                 license_text=(HERE/'licenses'/(t+'.txt')).read_text(encoding='utf-8'))
            for t in DIGESTS]

class HTTPSRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self,req,fp,code,msg,headers,newurl):
        if urlsplit(newurl).scheme!='https':
            raise ReviewError('模型镜像跳转协议异常')
        return super().redirect_request(req,fp,code,msg,headers,newurl)

def _fetch(digest,offset=0):
    direct=urllib.request.build_opener(urllib.request.ProxyHandler({}),HTTPSRedirect())
    req=urllib.request.Request(REGISTRY+digest)
    if offset:
        req.add_header('Range',f'bytes={offset}-')
    return direct.open(req,timeout=25)

class Manager:
    def __init__(self, submitted, root=ROOT):
        # submitted is supplied by authenticated backend, never by a browser request.
        self.submitted=submitted
        self.root=Path(root)
        self.proc=None
        self.close_job=None
        self.port=None
        self.lock=threading.RLock()
        self.checked=set()
        self.installer=threading.Lock()
        atexit.register(self.close)

    def _gate(self):
        if self.submitted() is not True:
            raise ReviewError('请先交卷，再打开本机复盘')

    def _modelpath(self,tier):
        manifest(tier)
        return self.root/'models/manifests/registry.ollama.ai/library/qwen2.5-coder'/tier

    def verified(self,path,item,check=lambda:None):
        try:
            st=path.stat()
            if st.st_size!=item['size']:
                return False
            key=(path,st.st_ino,st.st_mtime_ns,st.st_size,item['digest'])
            if key not in self.checked:
                h=hashlib.sha256()
                with path.open('rb') as f:
                    while block:=f.read(1024*1024):
                        check()
                        h.update(block)
                if h.hexdigest()!=item['digest'][7:]:
                    return False
                self.checked.add(key)
            return True
        except FileNotFoundError:
            return False

    def installed(self,tier):
        try:
            return self._modelpath(tier).read_bytes()==manifest(tier) and all(
                self.verified(self.blob(i),i) for i in layers(tier))
        except OSError:
            return False

    def blob(self,item):
        return self.root/'models/blobs'/item['digest'].replace(':','-')

    def available(self,tier):
        count=0
        for i in layers(tier):
            dest=self.blob(i)
            if self.verified(dest,i):
                count+=i['size']
            else:
                part=dest.with_suffix('.zxpart')
                if part.exists() and part.stat().st_size<=i['size']:
                    count+=part.stat().st_size
        return count

    def transfer(self,item,check,report):
        dest=self.blob(item)
        size=item['size']
        if self.verified(dest,item,check):
            return
        part=dest.with_suffix('.zxpart')
        offset=part.stat().st_size if part.exists() else 0
        if offset==size and self.verified(part,item,check):
            check()
            part.replace(dest)
            return
        if offset>=size:
            part.unlink(missing_ok=True)
            offset=0
        while True:
            check()
            try:
                response=_fetch(item['digest'],offset)
            except urllib.error.HTTPError as e:
                if not offset or e.code not in (400,403,405,416,501):
                    raise
                e.close()
                offset=0
                continue
            with response as r:
                check()
                if r.status==200:
                    offset=0
                elif (r.status!=206 or not offset or
                      r.headers.get('Content-Range')!=f'bytes {offset}-{size-1}/{size}'):
                    if offset:
                        offset=0
                        continue
                    raise ReviewError('下载范围异常')
                if int(r.headers.get('Content-Length',size-offset))!=size-offset:
                    if offset:
                        offset=0
                        continue
                    raise ReviewError('下载长度异常')
                with part.open('ab' if offset else 'wb') as f:
                    report(offset)
                    while block:=r.read(256*1024):
                        check()
                        offset+=len(block)
                        if offset>size:
                            raise ReviewError('下载数据过长')
                        f.write(block)
                        report(offset)
                if offset!=size:
                    raise ReviewError('下载中断')
                if self.verified(part,item,check):
                    check()
                    part.replace(dest)
                    st=dest.stat()
                    self.checked.add((dest,st.st_ino,st.st_mtime_ns,size,item['digest']))
                    return
                part.unlink(missing_ok=True)
                report(0)
                if r.status!=206:
                    raise ReviewError('下载校验失败')
                offset=0

    def install(self,tier,confirmed_bytes,accepted_license,cancel,progress=lambda done,total:None):
        self._gate()
        items=layers(tier)
        if sha(HERE/'licenses'/(tier+'.txt')) != items[-1]['digest'][7:]:
            raise ReviewError('模型许可文件校验失败')
        total=sum(i['size'] for i in items)
        if type(confirmed_bytes)!=int or confirmed_bytes!=total or accepted_license is not True:
            raise ReviewError('请先确认下载大小、许可和保存位置')
        if not self.installer.acquire(blocking=False):
            raise ReviewError('已有模型准备任务')
        try:
            blobs=self.root/'models/blobs'
            blobs.mkdir(parents=True,exist_ok=True)
            def check():
                self._gate()
                if cancel.is_set():
                    raise ReviewError('已停止')
            done=0
            for item in items:
                check()
                self.transfer(item,check,lambda n:progress(done+n,total))
                done+=item['size']
                progress(done,total)
            check()
            path=self._modelpath(tier)
            path.parent.mkdir(parents=True,exist_ok=True)
            temp=path.with_suffix('.part')
            temp.write_bytes(manifest(tier))
            temp.replace(path)
            return dict(installed=True,model='qwen2.5-coder:'+tier)
        finally:
            self.installer.release()

    def _owns_listener(self):
        if not self.proc or self.proc.poll() is not None:
            return False
        cmd=Path(os.environ['SystemRoot'])/'System32/netstat.exe'
        rows=subprocess.check_output([str(cmd),'-ano','-p','tcp'],timeout=4,
                                    creationflags=subprocess.CREATE_NO_WINDOW).splitlines()
        addr=f'127.0.0.1:{self.port}'.encode()
        return any(len(r)==5 and r[0]==b'TCP' and r[1]==addr and r[2]==b'0.0.0.0:0'
                   and r[-1]==str(self.proc.pid).encode() for r in map(bytes.split,rows))

    def _json(self,path,body=None):
        self._gate()
        if not self._owns_listener():
            raise ReviewError('独立运行器未就绪')
        conn=http.client.HTTPConnection('127.0.0.1',self.port,timeout=75 if body else 3)
        try:
            conn.request('GET' if body is None else 'POST',path,
                         None if body is None else json.dumps(body).encode(),{'Content-Type':'application/json'})
            r=conn.getresponse()
            if r.status!=200:
                raise ReviewError('本机运行器请求失败')
            data=r.read(65537)
            if len(data)>65536:
                raise ReviewError('响应过长')
            return json.loads(data)
        finally:
            conn.close()

    def start(self,tier):
        self._gate()
        exe=self.root/'runtime/ollama/ollama.exe'
        if not exe.is_file() or sha(exe)!=EXE_SHA:
            raise ReviewError('运行器未安装或校验失败')
        if not self.installed(tier):
            raise ReviewError('请选择并下载模型')
        if os.name!='nt':
            raise ReviewError('运行器需 Windows x64')
        with self.lock:
            if self._owns_listener():
                return
            self.close()
            state=self.root/'ollama-state'
            for key in ('home','local','tmp','roaming'):
                (state/key).mkdir(parents=True,exist_ok=True)
            with socket.socket() as sock:
                sock.bind(('127.0.0.1',0))
                self.port=sock.getsockname()[1]
            env={k:os.environ[k] for k in ('SystemRoot','WINDIR') if k in os.environ}
            env.update(OLLAMA_HOST=f'127.0.0.1:{self.port}',OLLAMA_NO_CLOUD='1',
                       OLLAMA_MODELS=str(self.root/'models'),OLLAMA_CONTEXT_LENGTH='4096',
                       OLLAMA_NUM_PARALLEL='1',OLLAMA_MAX_LOADED_MODELS='1',USERPROFILE=str(state/'home'),
                       HOME=str(state/'home'),LOCALAPPDATA=str(state/'local'),APPDATA=str(state/'roaming'),
                       TEMP=str(state/'tmp'),TMP=str(state/'tmp'))
            self.proc=subprocess.Popen([str(exe),'serve'],env=env,cwd=exe.parent,
                      stdin=subprocess.DEVNULL,stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL,
                      creationflags=subprocess.CREATE_NO_WINDOW)
            try:
                from windows_job import attach
                self.close_job=attach(self.proc)
                for _ in range(50):
                    if self.proc.poll() is not None:
                        break
                    if self._owns_listener():
                        if (self._json('/api/status').get('cloud',{}).get('disabled') is True and
                            self._json('/api/version').get('version')==VERSION):
                            return
                        break
                    time.sleep(.2)
                raise ReviewError('独立实例启动失败或未禁云')
            except BaseException:
                self.close()
                raise

    def chat_review(self,tier,payload):
        # Internal adapter for ai_review's server-generated structured messages.
        self._gate()
        with self.lock:
            self.start(tier)
            if self._json('/api/status').get('cloud',{}).get('disabled') is not True:
                raise ReviewError('禁云状态未确认')
            return self._json('/api/chat',dict(model='qwen2.5-coder:'+tier,
                   messages=payload['messages'],format=payload['format'],stream=False,
                   options=dict(num_ctx=4096,num_predict=512,temperature=.2)))

    def close(self):
        with self.lock:
            if self.close_job:
                self.close_job()
                self.close_job=None
            if self.proc and self.proc.poll() is None:
                self.proc.terminate()
                try:
                    self.proc.wait(timeout=5)
                except subprocess.TimeoutExpired:
                    self.proc.kill()
                    self.proc.wait()
            self.proc=None
            self.port=None
