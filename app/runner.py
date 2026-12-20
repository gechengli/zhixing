"""本机可信代码专用。资源保护不等于文件系统或网络隔离。"""
import os, subprocess as sp, sys, time, threading, signal, shutil, tempfile, locale
from pathlib import Path

WIN=os.name=='nt'
HERE=Path(__file__).resolve()

if WIN:
    import ctypes as ct
    from ctypes import wintypes as wt
    kernel=ct.WinDLL('kernel32',use_last_error=True)
    kernel.SetErrorMode(0x0001|0x0002|0x8000)
    class Limits(ct.Structure):
        _fields_=[('perProcess',ct.c_longlong),('perJob',ct.c_longlong),('flags',wt.DWORD),
         ('wsMin',ct.c_size_t),('wsMax',ct.c_size_t),('active',wt.DWORD),('mask',ct.c_size_t),
         ('priority',wt.DWORD),('sched',wt.DWORD),('io',ct.c_uint64*6),('pm',ct.c_size_t),
         ('jm',ct.c_size_t),('peak',ct.c_size_t),('peakJob',ct.c_size_t)]
    kernel.CreateJobObjectW.restype=wt.HANDLE
    kernel.CreateJobObjectW.argtypes=[ct.c_void_p,wt.LPCWSTR]
    kernel.SetInformationJobObject.argtypes=[wt.HANDLE,ct.c_int,ct.c_void_p,wt.DWORD]
    kernel.AssignProcessToJobObject.argtypes=[wt.HANDLE,wt.HANDLE]
    kernel.CloseHandle.argtypes=[wt.HANDLE]
    def job():
        h=kernel.CreateJobObjectW(None,None)
        if not h:raise ct.WinError(ct.get_last_error())
        info=Limits();info.flags=0x2000
        if not kernel.SetInformationJobObject(h,9,ct.byref(info),ct.sizeof(info)):
            err=ct.get_last_error();kernel.CloseHandle(h);raise ct.WinError(err)
        return h


# The release build pins the adjacent x64 image. No CWD, PATH or registry lookup.
GATE_SHA256 = '60159bbf30550e7a9ca6f86dc5f7587398cf7ebe8c644c59b0f39b002d9fda44'
GATE_MODE = os.environ.get('ZHIXING_JUDGE_GATE', 'auto')  # native = fail closed for A/B
if WIN:
    import msvcrt
    kernel.CreateFileW.restype = wt.HANDLE
    kernel.CreateFileW.argtypes = [wt.LPCWSTR, wt.DWORD, wt.DWORD, ct.c_void_p,
                                   wt.DWORD, wt.DWORD, wt.HANDLE]

def _open_gate(path):
    # Allow other readers (including the loader), deny write/delete during
    # verification + launch. Do not follow a final-component reparse point.
    h = kernel.CreateFileW(str(path), 0x80000000, 1, None, 3, 0x00200000, None)
    if h == wt.HANDLE(-1).value:
        raise ct.WinError(ct.get_last_error())
    try:
        fd = msvcrt.open_osfhandle(h, os.O_RDONLY | os.O_BINARY)
    except BaseException:
        kernel.CloseHandle(h)
        raise
    return os.fdopen(fd, 'rb')

def _verified_gate(path):
    import hashlib
    if path.is_symlink() or path.resolve(strict=True) != path or not path.is_file():
        raise OSError('原生守门程序路径异常。')
    f = _open_gate(path)
    try:
        # Bound the read even if the file was accidentally replaced.
        if hashlib.sha256(f.read(65537)).hexdigest() != GATE_SHA256:
            raise OSError('原生守门程序校验失败。')
        return f
    except BaseException:
        f.close()
        raise

def _start_windows(argv, **options):
    if GATE_MODE != 'python':
        path = HERE.with_name('zx_gate.exe')
        try:
            target = Path(argv[0])
            if not target.is_absolute() or target.suffix.lower() != '.exe':
                raise OSError('原生守门需要绝对的 exe 路径。')
            gate_file = _verified_gate(path)
            try:
                # Explicit application name, exactly one quoted prefix for
                # the gate. Delegate all child argument quoting to subprocess.
                cmd = '"' + str(path) + '" ' + sp.list2cmdline(argv)
                return sp.Popen(cmd, executable=str(path), **options)
            finally:
                gate_file.close()
        except OSError as ex:
            # At this point no G token has been sent. Once launched, neither
            # assignment failure nor a child error ever retries a submission.
            if GATE_MODE == 'native':
                raise
            import warnings
            warnings.warn('原生守门不可用，回退 4.6 Python 守门。' + str(ex), RuntimeWarning)
    old = [str(Path(sys.executable).with_name('python.exe')), '-I', '-B',
           str(HERE), '--gate', *argv]
    return sp.Popen(old, **options)

def compiler():
    # A missing or unusable toolchain must not stop the practice server.
    try:
        return _detect_compiler()
    except Exception:
        return None, {}

def _detect_compiler():
    env={k.upper(): v for k,v in os.environ.items()} if WIN else dict(os.environ)
    if WIN:
        for name in ('CL','_CL_','LINK','_LINK_'):
            env.pop(name,None)
        if env.get('INCLUDE') and shutil.which('cl.exe'):
            return shutil.which('cl.exe'),env
        vs=Path(env.get('PROGRAMFILES(X86)') or env.get('PROGRAMFILES') or r'C:\Program Files (x86)')/'Microsoft Visual Studio'/'Installer'/'vswhere.exe'
        try:
            if vs.is_file():
                root=sp.check_output([str(vs),'-latest','-products','*','-requires','Microsoft.VisualStudio.Component.VC.Tools.x86.x64','-property','installationPath','-utf8'],timeout=8,stdin=sp.DEVNULL,stderr=sp.DEVNULL,creationflags=sp.CREATE_NO_WINDOW).decode('utf-8-sig').strip()
                if root:
                    folder=Path(root)/'Common7'/'Tools'
                    # Only this fixed VS environment setup runs through cmd. No editor data is included.
                    cmd=str(Path(env.get('SYSTEMROOT') or env.get('WINDIR') or r'C:\Windows')/'System32'/'cmd.exe')
                    blob=sp.check_output([cmd,'/d','/u','/c','call VsDevCmd.bat -no_logo -arch=x64 -host_arch=x64 >nul && set'],cwd=folder,env=env,timeout=35,stdin=sp.DEVNULL,stderr=sp.DEVNULL,creationflags=sp.CREATE_NO_WINDOW)
                    vsenv=env.copy()
                    for line in blob.decode('utf-16-le').splitlines():
                        name,_,value=line.partition('=')
                        if name and _ and '\x00' not in line:vsenv[name.upper()]=value
                    cl=shutil.which('cl.exe',path=vsenv.get('PATH',''))
                    if cl and vsenv.get('INCLUDE'):return cl,vsenv
        except (OSError,sp.SubprocessError,ValueError,KeyError):pass
    return shutil.which('gcc') or shutil.which('clang'),env

def decode(b):
    for enc in ('utf-8',locale.getpreferredencoding(False),'gb18030'):
        try:return b.decode(enc)
        except UnicodeError:pass
    return b.decode('utf-8','replace')

def process(argv,folder,env,stdin,seconds,cap):
    start=time.monotonic()
    j=job() if WIN else None
    p=None;over=threading.Event();buffers=[bytearray(),bytearray()]
    status='OK';threads=[]
    try:
        # Both Windows gates block on stdin before creating any child.
        launch = _start_windows if WIN else sp.Popen
        p=launch(argv,stdin=sp.PIPE,stdout=sp.PIPE,stderr=sp.PIPE,cwd=folder,env=env,
                 start_new_session=not WIN,creationflags=sp.CREATE_NO_WINDOW if WIN else 0,bufsize=0)
        if WIN and not kernel.AssignProcessToJobObject(j,int(p._handle)):
            err=ct.get_last_error();p.kill();p.wait();raise ct.WinError(err)
        def receive(pipe,b):
            with pipe:
                while True:
                    chunk=pipe.read(4096)
                    if not chunk:return
                    room=cap-len(b)
                    b.extend(chunk[:room])
                    if len(chunk)>room:
                        over.set();return
        def send():
            try:
                with p.stdin:
                    s=memoryview((b'G' if WIN else b'')+stdin.encode())
                    while len(s):
                        count=p.stdin.write(s)
                        if not count:break
                        s=s[count:]
            except (BrokenPipeError,OSError):pass
        threads=[threading.Thread(target=receive,args=(pipe,b),daemon=True) for pipe,b in zip([p.stdout,p.stderr],buffers)]
        threads.append(threading.Thread(target=send,daemon=True))
        for t in threads:t.start()
        while p.poll() is None:
            if over.wait(.005):break
            if time.monotonic()-start>seconds:status='TLE';break
    finally:
        if WIN:kernel.CloseHandle(j)
        elif p:
            try:os.killpg(p.pid,signal.SIGKILL)
            except ProcessLookupError:pass
        if p:
            p.wait(timeout=3)
            for t in threads:t.join(timeout=1)
    if over.is_set():status='OLE'
    elif status=='OK' and p.returncode:status='RE'
    return dict(status=status,out=decode(buffers[0]),err=decode(buffers[1]),ms=round(1000*(time.monotonic()-start)),exit=p.returncode)

LANGS=('c','cpp','py','java','js')
NAMES={'c':'C','cpp':'C++','py':'Python 3','java':'Java JDK','js':'Node.js'}

def _program(name,folders=()):
    leaf=name+('.exe' if WIN else '')
    paths=[*folders,*os.environ.get('PATH','').split(os.pathsep)]
    for folder in paths:
        if not folder:continue
        try:
            p=Path(folder)/leaf
            if not p.is_absolute() or not p.is_file():continue
            p=p.resolve()
            if any(t in str(p).lower() for t in ('chatgpt','codex','windowsapps')):continue
            if os.access(p,os.X_OK) and (not WIN or p.suffix.lower()=='.exe'):return str(p)
        except (OSError,ValueError):continue
    return None

def tools_for(cc):
    tools={'c':cc}
    try:
        tools['cpp']=cc if cc and Path(cc).name.lower()=='cl.exe' else _program('g++') or _program('clang++')
        py=Path(sys.executable).with_name('python.exe') if WIN else Path(sys.executable)
        tools['py']=str(py) if py.is_file() else None
    except OSError:pass
    portable=Path.home()/'AppData'/'Local'/'Zhixing'/'toolchains'
    pf=[Path(os.environ.get(k,'')) for k in ('ProgramFiles','ProgramFiles(x86)') if os.environ.get(k)]
    try:
        tools['js']=_program('node',([portable/'nodejs'] if WIN else [])+[p/'nodejs' for p in pf])
    except OSError:pass
    try:
        dirs=[Path(os.environ['JAVA_HOME'])/'bin'] if os.environ.get('JAVA_HOME') else []
        if WIN:dirs[:0]=sorted(portable.glob('jdk*/bin'),reverse=True)
        for p in pf:
            for sub in ('Java','Eclipse Adoptium','Microsoft','Amazon Corretto'):
                dirs.extend(sorted((p/sub).glob('jdk*/bin'),reverse=True))
        javac=_program('javac',dirs)
        java=_program('java',[Path(javac).parent] if javac else dirs)
        if java and javac and Path(java).parent==Path(javac).parent:
            tools['java']=(java,[javac])
        elif java and not WIN:
            # Some Linux distributions ship the JDK compiler module without the javac symlink.
            modules=sp.check_output([java,'--list-modules'],timeout=4,stderr=sp.DEVNULL,stdin=sp.DEVNULL)
            if b'jdk.compiler@' in modules:
                tools['java']=(java,[java,'-m','jdk.compiler/com.sun.tools.javac.Main'])
    except (OSError,ValueError,sp.SubprocessError):pass
    return tools

def commands(lang,tool,wd):
    exe=Path(wd)/('main.exe' if WIN else 'main')
    if lang in ('c','cpp'):
        cpp=lang=='cpp'
        name='main.cpp' if cpp else 'main.c'
        if Path(tool).name.lower()=='cl.exe':
            opts=['/TP','/std:c++17','/EHsc'] if cpp else ['/TC','/std:c11']
            args=[tool,'/nologo',*opts,'/utf-8','/W3','/D_CRT_SECURE_NO_WARNINGS',name,'/Femain.exe','/link','/INCREMENTAL:NO']
        else:
            args=[tool,'-std=c++17' if cpp else '-std=c11','-Wall','-Wextra',name,'-o',exe.name,'-lm']
        return name,args,[str(exe)],exe
    if lang=='py':
        args=[tool,'-I','-B','-X','utf8']
        return 'main.py',args+['-m','py_compile','main.py'],args+['main.py'],None
    if lang=='js':
        return 'main.cjs',[tool,'--check','main.cjs'],[tool,'main.cjs'],None
    if lang=='java':
        java,javac=tool
        return 'Main.java',javac+['-encoding','UTF-8','-proc:none','-d','.','Main.java'],[java,'-Dfile.encoding=UTF-8','-cp','.','Main'],Path(wd)/'Main.class'
    raise ValueError('不支持的语言。')

def judge(tool,code,k,tests,action,seed,compare,lang='c',*,progress=None):
    # Optional ordinary-practice UI signal. Never publish output or verdicts.
    def report(stage, done):
        if progress is not None:
            try:
                progress(dict(stage=stage, done=done, total=len(tests)))
            except Exception:
                pass  # A disconnected UI must not abort or change judging.

    cc,env=tool
    if lang not in LANGS:raise ValueError('不支持的语言。')
    if not cc:raise ValueError('未检测到 '+NAMES[lang]+' 运行环境。')
    if not code.strip():raise ValueError('请先写代码。')
    if len(code.encode())>131072:raise ValueError('源文件超过 128 KiB。')
    with tempfile.TemporaryDirectory(prefix='zx_c_') as wd:
        name,args,run,artifact=commands(lang,cc,wd)
        (Path(wd)/name).write_bytes(code.encode())
        env=dict(env,TMP=wd,TEMP=wd,TMPDIR=wd)
        for key in ('NODE_OPTIONS','NODE_PATH','JAVA_TOOL_OPTIONS','JDK_JAVA_OPTIONS','JDK_JAVAC_OPTIONS','_JAVA_OPTIONS','CLASSPATH'):
            env.pop(key,None)
        report('compile', 0)
        build=process(args,wd,env,'',25,32768)
        out=dict(build=build,rows=[],status='CE',seed=seed,action=action,total=len(tests),lang=lang)
        if build['status']!='OK':return out
        if artifact and not artifact.is_file():
            build['err']+='\n未生成 '+artifact.name+('，请使用 Main 类。' if lang=='java' else '。')
            return out

        report('run', 0)
        for label,x,y in tests:
            line=x+('\n' if x and not x.endswith('\n') else '')
            a=process(run,wd,env,line,2,16384)
            if a['status']=='OK' and y is not None:
                ok=compare(k,x,a['out'],y)
                a['status']=('匹配' if action=='sample' or k in (11,17) else 'AC') if ok else 'WA'
            a.update(label=label,input=x,want=y)
            out['rows'].append(a)
            report('run', len(out['rows']))
            if a['status'] in ('RE','TLE','OLE'):break
        out['status']=next((z['status'] for z in out['rows'] if z['status'] in ('RE','TLE','OLE','WA')),out['rows'][-1]['status'])
        return out

if __name__=='__main__' and WIN and sys.argv[1:2]==['--gate']:
    import msvcrt
    msvcrt.setmode(0,os.O_BINARY)
    if os.read(0,1)!=b'G':sys.exit(2)
    rc=sp.call(sys.argv[2:],stdin=sys.stdin,stdout=sys.stdout,stderr=sys.stderr,creationflags=sp.CREATE_NO_WINDOW)
    sys.exit(rc if 0<=rc<256 else 1)

