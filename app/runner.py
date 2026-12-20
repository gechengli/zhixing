"""Language discovery, sandboxed compilation and comparison."""
import locale, os, shutil, subprocess as sp, sys
from pathlib import Path

WIN = os.name == "nt"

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
            args=[tool,'/nologo',*opts,'/utf-8','/W3','/MT','/D_CRT_SECURE_NO_WARNINGS','/c',name,'/Fomain.obj']
        else:
            args=[tool,'-std=c++17' if cpp else '-std=c11','-Wall','-Wextra',name,'-o',exe.name,'-lm']
        return name,args,[str(exe)],exe
    if lang=='py':
        args=[tool,'-I','-B','-X','utf8']
        return 'main.py',args+['-m','py_compile','main.py'],args+['main.py'],None
    if lang=='js':
        check = (
            "const input = require('node:fs').readFileSync('main.cjs', 'utf8');"
            "const source = input.replace(/^\\uFEFF/, '').replace(/^#![^\\r\\n]*/, '');"
            "new (require('node:vm').Script)(require('node:module').wrap(source), "
            "{ filename: 'main.cjs' });"
        )
        return 'main.cjs',[tool,'-e',check],[tool,'--preserve-symlinks-main','main.cjs'],None
    if lang=='java':
        java,javac=tool
        return 'Main.java',javac+['-encoding','UTF-8','-proc:none','-d','.','Main.java'],[java,'-Xmx128m','-XX:-UsePerfData','-Dfile.encoding=UTF-8','-cp','.','Main'],Path(wd)/'Main.class'
    raise ValueError('不支持的语言。')

def sandbox_module():
    if not WIN:
        raise OSError('当前系统没有可用的评测沙箱，代码未运行，未判分。')
    try:
        import judge_sandbox as sandbox
    except (ImportError, AttributeError, OSError) as ex:
        raise OSError('当前系统没有可用的评测沙箱，代码未运行，未判分。') from ex

    return sandbox


def stage(box, argv, folder, variables, stdin, seconds, cap, mib):
    status, streams, ms, rc = box.run(argv, folder, variables, stdin, seconds, cap, mib << 20)
    return dict(status=status,out=decode(streams[0]),err=decode(streams[1]),ms=ms,exit=rc)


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
    sandbox = sandbox_module()

    with sandbox.session(lang,cc,env) as (box, tool, variables, compiling, running):
        name,args,_,artifact=commands(lang,tool,compiling)
        (compiling/name).write_bytes(code.encode())
        report('compile', 0)
        memory = 1024 if lang == 'java' else 768
        build=stage(box,args,compiling,variables,'',25,32768,memory)
        out=dict(build=build,rows=[],status='CE',seed=seed,action=action,total=len(tests),lang=lang)
        if build['status']!='OK':return out
        if lang in ('c','cpp'):
            link=[str(Path(tool).with_name('link.exe')),'/NOLOGO','/INCREMENTAL:NO','/OUT:main.exe','main.obj']
            linked=stage(box,link,compiling,variables,'',25,32768,memory)
            for key in ('out','err'):
                linked[key]=(build[key]+linked[key])[:32768]
            linked['ms']+=build['ms']
            out['build']=build=linked
            if build['status']!='OK':return out
        if artifact and not artifact.is_file():
            build['err']+='\n未生成 '+artifact.name+('，请使用 Main 类。' if lang=='java' else '。')
            return out
        sandbox.freeze(lang,compiling,running,name,artifact)
        sandbox.remove_build_area(compiling,running)
        _,_,run,_=commands(lang,tool,running)

        report('run', 0)
        for label,x,y in tests:
            line=x+('\n' if x and not x.endswith('\n') else '')
            a=stage(box,run,running,{},line,2,16384,sandbox.MEMORY[lang])
            if a['status']=='OK' and y is not None:
                ok=compare(k,x,a['out'],y)
                a['status']=('匹配' if action=='sample' or k in (11,17) else 'AC') if ok else 'WA'
            a.update(label=label,input=x,want=y)
            out['rows'].append(a)
            report('run', len(out['rows']))
            if a['status'] in ('RE','TLE','OLE'):break
        out['status']=next((z['status'] for z in out['rows'] if z['status'] in ('RE','TLE','OLE','WA')),out['rows'][-1]['status'])
        return out


def close():
    if WIN and 'judge_sandbox' in sys.modules:
        sys.modules['judge_sandbox'].close()
