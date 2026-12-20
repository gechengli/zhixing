"""Backend for the submitted-exam review panel. No I/O on import."""
import atexit
import hashlib
import http.client
import json
import os
from pathlib import Path
import socket
import subprocess
import tempfile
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

def _fetch(digest):
    direct=urllib.request.build_opener(urllib.request.ProxyHandler({}),HTTPSRedirect())
    return direct.open(REGISTRY+digest,timeout=25)

class Manager:
    def __init__(self, submitted, root=ROOT):
        # submitted is supplied by authenticated backend, never by a browser request.
        self.submitted=submitted
        self.root=Path(root)
        self.proc=None
        self.close_job=None
        self.port=None
        self.lock=threading.RLock()
        self.installer=threading.Lock()
        atexit.register(self.close)

    def _gate(self):
        if self.submitted() is not True:
            raise ReviewError('请先交卷，再打开本机复盘')

    def _modelpath(self,tier):
        manifest(tier)
        return self.root/'models/manifests/registry.ollama.ai/library/qwen2.5-coder'/tier

    def installed(self,tier):
        path=self._modelpath(tier)
        blobs=self.root/'models/blobs'
        try:
            return path.read_bytes()==manifest(tier) and all(
                (blobs/l['digest'].replace(':','-')).stat().st_size==l['size'] for l in layers(tier))
        except OSError:
            return False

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
            done=0
            for item in items:
                self._gate()
                if cancel.is_set():
                    raise ReviewError('已取消')
                digest=item['digest']
                dest=blobs/digest.replace(':','-')
                if not (dest.is_file() and dest.stat().st_size==item['size'] and sha(dest)==digest[7:]):
                    with tempfile.NamedTemporaryFile(dir=blobs,delete=False) as f:
                        temp=Path(f.name)
                    try:
                        count=0
                        h=hashlib.sha256()
                        with _fetch(digest) as resp,temp.open('wb') as f:
                            while block:=resp.read(1024*1024):
                                self._gate()
                                if cancel.is_set():
                                    raise ReviewError('已取消')
                                count+=len(block)
                                if count>item['size']:
                                    raise ReviewError('下载内容长度异常')
                                h.update(block)
                                f.write(block)
                                progress(done+count,total)
                        if count!=item['size'] or h.hexdigest()!=digest[7:]:
                            raise ReviewError('下载内容校验失败')
                        temp.replace(dest)
                    finally:
                        temp.unlink(missing_ok=True)
                done+=item['size']
            self._gate()
            if cancel.is_set():
                raise ReviewError('已取消')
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
