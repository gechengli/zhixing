"""Public release checks with no production source configured by default."""
import http.client
import os, sys, hashlib, subprocess, ctypes, contextlib
import json
import re
import threading
import urllib.request
from pathlib import Path

CURRENT = '4.7.1'
REPOSITORY = None
TIMEOUT = 4
MAX_RESPONSE = 256 * 1024

def version(value):
    match = re.fullmatch(r'v?(0|[1-9][0-9]{0,5})\.(0|[1-9][0-9]{0,5})(?:\.(0|[1-9][0-9]{0,5}))?', value) if isinstance(value, str) else None
    return tuple(int(part or 0) for part in match.groups()) if match else None

class NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, *args, **kwargs):
        return None

def fetch_json(url):
    request = urllib.request.Request(url, headers={
        'Accept':'application/vnd.github+json',
        'X-GitHub-Api-Version':'2022-11-28',
        'User-Agent':'Zhixing-Version-Check',
    })
    opener = urllib.request.build_opener(urllib.request.ProxyHandler({}), NoRedirect())
    with opener.open(request, timeout=TIMEOUT) as response:
        raw = response.read(MAX_RESPONSE + 1)
    if len(raw) > MAX_RESPONSE:
        raise ValueError('release response exceeds size limit')
    return json.loads(raw)

class Updates:
    def __init__(self, workspace, save, repository=REPOSITORY, fetch=fetch_json, current=CURRENT):
        if repository is not None and not re.fullmatch(r'[A-Za-z0-9][A-Za-z0-9-]{0,38}/[A-Za-z0-9_][A-Za-z0-9_.-]{0,99}', repository):
            raise ValueError('invalid GitHub repository')
        if not version(current):
            raise ValueError('invalid application version')
        self.path = Path(workspace) / 'update-preferences.json'
        self.save = save
        self.repository = repository
        self.current = current
        self.fetch = fetch
        self.encoded=None
        self.queued=None
        self.report=self.path.with_name('update-result.txt')
        self.offer = None
        self.lock = threading.Lock()
        self.active = threading.Lock()

    def prefs(self):
        try:
            with self.path.open('rb') as stream:
                data = json.loads(stream.read(4096))
            later = data.get('later')
            return {'auto':data.get('auto') is True, 'later':later if version(later) else None}
        except (OSError, ValueError, AttributeError):
            return {'auto':False, 'later':None}

    def handle(self, action, data):
        with self.lock:
            prefs = self.prefs()
            if action == 'updatePrefs':
                try:
                    message=self.report.read_text('utf8')[:300]
                except (OSError,UnicodeError):
                    message=''
                return dict(prefs,current=self.current,enabled=bool(self.repository and MANIFEST_CERT and INSTALLER_CERT),installation=message)
            if action=='updateExit':
                if (self.active.locked() or data.get('confirmed') is not True or not self.repository or not self.offer
                        or self.offer['tag']!=data.get('tag') or not self.ready(self.offer['tag'])):
                    raise ValueError('无可信更新包')
                self.queued=self.offer['tag']
                return dict(queued=True)
            if action == 'updateDownload':
                if self.offer and data.get('tag') == self.offer['tag']:
                    return {'url':self.offer['url']}
                raise ValueError('请先检查可用更新。')
            if action in ('updateLater', 'updateAuto'):
                if action == 'updateAuto' and type(data.get('enabled')) is bool:
                    prefs['auto'] = data['enabled']
                elif action == 'updateLater' and self.offer and data.get('tag') == self.offer['tag']:
                    self.queued=None
                    prefs['later'] = self.offer['tag']
                else:
                    raise ValueError('更新设置无效。')
                self.save(self.path, json.dumps(prefs).encode('utf-8'))
                return prefs
            if action != 'updateCheck':
                raise ValueError('未知更新操作。')
            if not self.repository or not MANIFEST_CERT or not INSTALLER_CERT or (data.get('automatic') is True and not prefs['auto']):
                return {'status':'disabled'}
        if not self.active.acquire(False):
            return {'status':'checking'}
        try:
            return self.check()
        finally:
            self.active.release()

    def check(self):
        try:
            release = self.fetch(f'https://api.github.com/repos/{self.repository}/releases/latest')
        except (OSError, ValueError, http.client.HTTPException):
            return {'status':'offline'}
        tag = release.get('tag_name') if isinstance(release, dict) else None
        candidate = version(tag)
        if (candidate is None or candidate <= version(self.current)
                or release.get('draft') is not False or release.get('prerelease') is not False):
            with self.lock:
                self.offer = None
                self.queued=None
            return {'status':'current'}
        url = f'https://github.com/{self.repository}/releases/tag/{tag}'
        if release.get('html_url') != url:
            return {'status':'offline'}
        encoded=release.get('body')
        try:
            if self.repository!=REPOSITORY:
                raise ValueError()
            doc=parse_manifest(encoded,tag)
            notes=doc['notes']
        except (OSError,ValueError,TypeError,RecursionError):
            with self.lock:
                self.queued=None
                self.offer=None
            return {'status':'untrusted'}
        with self.lock:
            if self.encoded!=encoded:
                self.queued=None
            self.encoded=encoded
            self.offer = {'size':doc['size'],'tag':tag, 'url':url, 'notes':notes[:6000] if isinstance(notes,str) else ''}
            later = version(self.prefs()['later'])
            if self.queued!=tag:
                self.queued=None
            return dict(self.offer,status='new',ready=self.ready(tag),queued=self.queued==tag,
                        dismissed=not self.queued and later is not None and candidate<=later)

    def acquire_package(self,data,allowed):
        if not self.active.acquire(False):
            raise ValueError('已有更新任务')
        try:
            with self.lock:
                if (not self.offer or self.queued or self.offer['tag']!=data.get('tag')
                        or data.get('confirmed') is not True or not allowed()):
                    raise ValueError('请重新检查更新')
                tag=self.offer['tag']
            retrieve(self.path.parent,self.encoded,tag,allowed)
            if not self.ready(tag):
                raise ValueError('未通过安装验证')
            return dict(ready=True,tag=tag)
        finally:
            self.active.release()

    def ready(self,tag):
        try:
            if not self.encoded or (self.path.parent/('Zhixing-'+tag+'-win-x64.p7b64')).stat().st_size!=len(self.encoded):
                return False
            if (self.path.parent/('Zhixing-'+tag+'-win-x64.p7b64')).read_bytes()!=self.encoded.encode('ascii'):
                return False
            with trusted(self.repository,tag,self.path.parent):
                return True
        except (ValueError,OSError):
            return False

    def finish(self,skip):
        if not self.queued:
            return
        try:
            self.report.write_text('未安装更新，请在空闲时重新检查安装包。','utf8')
            if (skip or self.active.locked() or not self.offer or self.offer['tag']!=self.queued
                    or self.repository!=REPOSITORY):
                return
            launch(self.queued,hashlib.sha256(self.encoded.encode('ascii')).hexdigest())
        except (OSError,ValueError,subprocess.SubprocessError):
            return

ROOT=Path(__file__).resolve().parent.parent
HOST=ROOT/'知行.exe'
import base64, tempfile, time
from urllib.parse import urlsplit
# Set only at audited build time, never from workspace, environment or release.
MANIFEST_CERT = ''
INSTALLER_CERT = ''
MAX_PACKAGE = 512 * 1024 * 1024
VERIFY = r"""
$ErrorActionPreference='Stop'
Add-Type -AssemblyName System.Security
if ($env:ZX_KIND -eq 'manifest') {
    $cms=New-Object System.Security.Cryptography.Pkcs.SignedCms
    $cms.Decode([Convert]::FromBase64String([Console]::In.ReadToEnd()))
    if ($cms.SignerInfos.Count -ne 1 -or $cms.SignerInfos[0].DigestAlgorithm.Value -ne '2.16.840.1.101.3.4.2.1'){throw 'signer'}
    $cms.CheckSignature($true)
    $cert=$cms.SignerInfos[0].Certificate
    if ($cert.NotBefore -gt (Get-Date) -or $cert.NotAfter -lt (Get-Date)){throw 'expired'}
    $out=[Convert]::ToBase64String($cms.ContentInfo.Content)
} else {
    $sig=Get-AuthenticodeSignature -LiteralPath $env:ZX_FILE
    if ($sig.Status -ne 'Valid' -or $sig.SignatureType -ne 'Authenticode'){throw 'signature'}
    $cert=$sig.SignerCertificate
    $out='OK'
}
$fp=[BitConverter]::ToString([Security.Cryptography.SHA256]::Create().ComputeHash($cert.RawData)).Replace('-','')
if ($fp -ne $env:ZX_PIN){throw 'unexpected signer'}
[Console]::Write($out)
"""
def verify(kind,pin,content='',path=''):
    if not re.fullmatch('[a-fA-F0-9]{64}',pin):
        raise ValueError('未配置可信签名者')
    buf=ctypes.create_unicode_buffer(32768)
    if not ctypes.windll.kernel32.GetSystemDirectoryW(buf,len(buf)):
        raise ValueError('系统目录不可用')
    system=Path(buf.value)
    env=dict(os.environ,ZX_KIND=kind,ZX_PIN=pin,ZX_FILE=str(path),
             PSModulePath=str(system/'WindowsPowerShell/v1.0/Modules'))
    try:
        r=subprocess.run([str(system/'WindowsPowerShell/v1.0/powershell.exe'),
            '-NoLogo','-NoProfile','-NonInteractive','-EncodedCommand',
            base64.b64encode(VERIFY.encode('utf-16le')).decode()],input=content.encode('ascii'),
            capture_output=True,env=env,cwd=system,timeout=25,creationflags=subprocess.CREATE_NO_WINDOW)
    except subprocess.SubprocessError as e:
        raise ValueError('签名检查超时') from e
    if r.returncode or not r.stdout:
        raise ValueError('签名验证失败')
    return r.stdout

def parse_manifest(encoded,tag):
    if not isinstance(encoded,str) or not 0<len(encoded)<=64000 or not version(tag):
        raise ValueError('清单格式错误')
    doc=json.loads(base64.b64decode(verify('manifest',MANIFEST_CERT,encoded),validate=True))
    if (not isinstance(doc,dict) or doc.get('product')!='Zhixing' or doc.get('repo')!=REPOSITORY
        or doc.get('tag')!=tag or doc.get('platform')!='win-x64' or doc.get('schema')!=1
        or doc.get('name')!='Zhixing-'+tag+'-win-x64.exe'
        or type(doc.get('size'))!=int or not 0<doc['size']<=MAX_PACKAGE
        or type(doc.get('expires'))!=int or doc['expires']<=time.time()
        or not isinstance(doc.get('notes'),str) or not isinstance(doc.get('sha256'),str)
        or not re.fullmatch('[a-f0-9]{64}',doc['sha256'])):
        raise ValueError('版本清单不匹配')
    return doc

class AssetRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self,req,fp,code,msg,headers,newurl):
        u=urlsplit(newurl)
        if (u.scheme!='https' or u.netloc!='release-assets.githubusercontent.com'
                or urlsplit(req.full_url).netloc!='github.com'):
            raise ValueError('更新下载地址不匹配')
        return super().redirect_request(req,fp,code,msg,headers,newurl)

def asset(doc):
    url=f"https://github.com/{REPOSITORY}/releases/download/{doc['tag']}/{doc['name']}"
    return urllib.request.build_opener(urllib.request.ProxyHandler({}),AssetRedirect()).open(url,timeout=15)

@contextlib.contextmanager
def checked(path,doc):
    import msvcrt,_winapi
    if path.resolve()!=path.absolute():
        raise ValueError('安装路径异常')
    handle=_winapi.CreateFile(str(path),0x80000000,1,0,3,0,0)
    with os.fdopen(msvcrt.open_osfhandle(handle,os.O_RDONLY|os.O_BINARY),'rb') as stream:
        if os.fstat(stream.fileno()).st_size!=doc['size'] or hashlib.file_digest(stream,'sha256').hexdigest()!=doc['sha256']:
            raise ValueError('安装包校验失败')
        if verify('installer',INSTALLER_CERT,path=path)!=b'OK':
            raise ValueError('安装包签名错误')
        yield path

def retrieve(workspace,encoded,tag,allowed):
    doc=parse_manifest(encoded,tag)
    target=workspace/doc['name']
    temp=meta=None
    try:
        deadline=time.monotonic()+900
        with tempfile.NamedTemporaryFile(dir=workspace,suffix='.exe',delete=False) as f:
            temp=Path(f.name)
            with asset(doc) as resp:
                if (resp.status!=200 or resp.headers.get_all('Content-Length')!=[str(doc['size'])]
                        or resp.headers.get('Transfer-Encoding') or resp.headers.get('Content-Encoding')):
                    raise ValueError('安装包长度不符')
                remaining=doc['size']
                while remaining:
                    if not allowed() or time.monotonic()>deadline:
                        raise ValueError('更新下载已停止')
                    chunk=resp.read1(min(262144,remaining))
                    if not chunk:
                        raise ValueError('更新包未下载完整')
                    f.write(chunk)
                    remaining-=len(chunk)
        with checked(temp,doc):
            pass
        with tempfile.NamedTemporaryFile(dir=workspace,delete=False) as f:
            meta=Path(f.name)
            f.write(encoded.encode('ascii'))
        if not allowed():
            raise ValueError('更新下载已停止')
        temp.replace(target)
        meta.replace(target.with_suffix('.p7b64'))
    finally:
        for p in (temp,meta):
            if p:p.unlink(missing_ok=True)

@contextlib.contextmanager
def trusted(repo,tag,workspace,identity=None):
    if (not repo or repo!=REPOSITORY or not version(tag) or version(tag)<=version(CURRENT)
            or os.name!='nt' or sys.maxsize<=2**32):
        raise ValueError('无匹配发行包')
    path=workspace/('Zhixing-'+tag+'-win-x64.exe')
    with path.with_suffix('.p7b64').open('r',encoding='ascii') as f:
        encoded=f.read(64001)
    if identity and hashlib.sha256(encoded.encode('ascii')).hexdigest()!=identity:
        raise ValueError('更新清单已变更')
    with checked(path,parse_manifest(encoded,tag)) as installer:
        yield installer



def launch(tag,identity):
    import _winapi
    from ctypes import wintypes as w
    kernel=ctypes.WinDLL('kernel32',use_last_error=True)
    query=kernel.QueryFullProcessImageNameW
    query.argtypes=[w.HANDLE,w.DWORD,w.LPWSTR,ctypes.POINTER(w.DWORD)]
    handles=[]
    try:
        for pid in (os.getppid(),os.getpid()):
            h=_winapi.OpenProcess(0x101000,True,pid)
            handles.append(h)
            buf=ctypes.create_unicode_buffer(32768)
            if not query(h,0,buf,ctypes.byref(w.DWORD(len(buf)))) or (len(handles)==1 and Path(buf.value)!=HOST):
                raise ValueError('启动器不匹配')
        info=subprocess.STARTUPINFO(lpAttributeList={'handle_list':handles})
        subprocess.Popen([sys.executable,'-I','-B',__file__,tag,identity,*map(str,handles)],
            startupinfo=info,creationflags=subprocess.CREATE_NO_WINDOW,cwd=ROOT,
            stdin=subprocess.DEVNULL,stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL)
    finally:
        for h in handles:
            _winapi.CloseHandle(h)

if __name__=='__main__' and len(sys.argv)==5:
    import _winapi
    workspace=ROOT/'workspace'
    report=workspace/'update-result.txt'
    for h in map(int,sys.argv[3:]):
        if _winapi.WaitForSingleObject(h,60000)!=0 or _winapi.GetExitCodeProcess(h)!=0:
            sys.exit(1)
    with trusted(REPOSITORY,sys.argv[1],workspace,sys.argv[2]) as installer:
        proc=subprocess.Popen([str(installer)],cwd=ROOT)
    code=proc.wait()
    report.write_text('安装程序已完成，请核对当前版本。' if code==0 else '更新安装失败，请检查安装日志。','utf8')
