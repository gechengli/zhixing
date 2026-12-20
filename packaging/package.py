"""Build the unsigned Windows browser edition using Windows Framework csc."""
from pathlib import Path
import hashlib, json, os, subprocess, tempfile, zipfile, re
root=Path(__file__).resolve().parents[1]
out=root.parent/'out'
out.mkdir(exist_ok=True)
target=out/'Zhixing-4.7.1-review-win-x64.zip'
with tempfile.TemporaryDirectory(dir=out) as tmp:
    exe=Path(tmp)/'知行.exe'
    compiler=Path(os.environ['SystemRoot'])/'Microsoft.NET/Framework64/v4.0.30319/csc.exe'
    subprocess.run([str(compiler),'/nologo','/platform:x64','/target:winexe','/optimize+','/codepage:65001',
                    '/out:'+str(exe),str(root/'packaging/Launcher.cs')],check=True)
    payload={'知行.exe':exe.read_bytes()}
    for p in (root/'app').rglob('*'):
        if not p.is_file():continue
        name=p.relative_to(root).as_posix()
        if p.suffix not in ('.py','.js','.cjs','.html','.css','.json','.txt'):continue
        if name.startswith('app/F47/private/') or (name.startswith('app/F47/papers/') and name!='app/F47/papers/list.json'):
            raise ValueError(name)
        data=p.read_bytes()
        if re.search(rb'(?i)Zhixing47-Acceptance|[A-Z]:\\Users\\|-----BEGIN [A-Z ]*PRIVATE KEY-----|github_pat_',data):raise ValueError(name)
        if p.suffix=='.py':compile(data,name,'exec')
        payload[name]=data
    for p in (root/'题库').glob('*.json'):
        payload['demo/'+p.name]=p.read_bytes()
    for n in ['LICENSE','THIRD-PARTY-NOTICES.md','docs/PRIVACY.md']:
        payload[n]= (root/n).read_bytes()
    digest=lambda b:hashlib.sha256(b).hexdigest()
    with zipfile.ZipFile(target,'w',zipfile.ZIP_DEFLATED) as z:
        z.writestr('manage.py',(root/'packaging/manage.py').read_bytes())
        z.writestr('README.md',(root/'packaging/INSTALL.md').read_bytes())
        z.writestr('files.json',json.dumps({n:digest(b) for n,b in payload.items()},ensure_ascii=False))
        for n,b in payload.items():z.writestr('payload/'+n,b)
    with zipfile.ZipFile(target) as z:assert z.testzip() is None
    print(target.name,digest(target.read_bytes()),len(payload))
