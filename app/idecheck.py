"""Syntax-only checking; never links, executes or writes a submission."""
import re
import runner

MS = re.compile(r"(?:^|[\\/\n])(main\.(?:c|cpp))\((\d+)(?:,(\d+))?\)\s*:\s*(.*)$",re.I)
GCC = re.compile(r"(?:^|[\\/])(main\.(?:c|cpp)):(\d+):(\d+):\s*(.*)$",re.I)
quotes = re.compile(r"[‘’“”'\"‘’「『]([A-Za-z_]\w*)[‘’“”'\"’」』]")

def utf16(s):
    return len(s.encode("utf-16-le"))//2

def locate(text, column, message, as_bytes):
    if as_bytes:
        idx = len(text.encode('utf-8')[:max(column-1,0)].decode('utf-8','ignore'))
    else:
        idx = max(column-1,0)
    idx = min(idx,len(text))
    # Prefer a matching token on this line when the compiler includes it.
    # In particular, this avoids ambiguous byte/unit columns in localized MSVC.
    for symbol in quotes.findall(message):
        positions = [m.start() for m in re.finditer(r'\b'+re.escape(symbol)+r'\b',text)]
        if positions:
            nearest=min(positions,key=lambda p:abs(p-idx))
            if len(positions)==1 or abs(nearest-idx)<=8:
                return utf16(text[:nearest])+1,utf16(symbol)
    return utf16(text[:idx])+1,1

def diagnostics(out,code,ms):
    rows=[];text=code.split('\n')
    for l in out.splitlines():
        l=l.strip()
        m=(MS if ms else GCC).search(l)
        if not m:continue
        _,ll,cc,msg=m.groups()
        line=int(ll)
        if not 0<line<=len(text):continue
        c,n=locate(text[line-1],int(cc or 1),msg,not ms)
        kind='note' if re.match(r'(?:note|remark|附注|注意|备注)\s*[:：]',msg,re.I) else 'warning' if re.search(r'\bwarning\b|警告',msg,re.I) else 'error'
        row=dict(line=line,column=c,length=n,kind=kind,message=msg[:900])
        if row not in rows:rows.append(row)
        if len(rows)==18:break
    return rows

def check(tool,env,lang,code):
    if lang not in ('c','cpp') or type(code) is not str:raise ValueError('语法检查仅支持 C/C++ 源码。')
    if not code.strip():raise ValueError('代码区还是空的。')
    if len(code.encode('utf-8'))>65536:raise ValueError('语法检查上限为 64 KiB。')
    if not tool:raise ValueError('没有检测到本机 C/C++ 编译器。')
    cpp=lang=='cpp'
    name='main.cpp' if cpp else 'main.c'
    sandbox=runner.sandbox_module()
    with sandbox.session(lang,tool,env) as (box,compiler,variables,wd,_):
        (wd/name).write_bytes(code.encode('utf-8'))
        flags=['/TP','/std:c++17','/EHsc'] if cpp else ['/TC','/std:c11']
        args=[compiler,'/nologo','/Zs','/diagnostics:column','/utf-8','/W3',
              '/D_CRT_SECURE_NO_WARNINGS',*flags,name]
        result=runner.stage(box,args,wd,variables,'',10,16384,768)
        out=result['out']+'\n'+result['err']
        rows=diagnostics(out,code,True)
        cap={'TLE':'语法检查超时。','OLE':'编译器日志太长，已停止检查。'}
        return dict(clean=result['status']=='OK',items=rows,summary=cap.get(result['status'],out.replace(str(wd),'').strip()[:1600]))
