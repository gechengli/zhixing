"""Create a Windows native review ZIP from the official build and SDK notices."""
from pathlib import Path
import hashlib
import json
import sys
import zipfile

root = Path(__file__).resolve().parents[1]
publish, notice = map(Path, sys.argv[1:])
out = root.parent / 'out'
out.mkdir(exist_ok=True)
target = out / 'Zhixing-4.7.1-native-review-win-x64.zip'
program = {
    '知行.exe', '知行.dll', '知行.deps.json', '知行.runtimeconfig.json',
    'Microsoft.Web.WebView2.Core.dll', 'Microsoft.Web.WebView2.WinForms.dll', 'WebView2Loader.dll',
}
payload = {key: (publish / key).read_bytes() for key in program}
for filename in ('LICENSE.txt', 'NOTICE.txt'):
    payload['docs/WebView2-SDK-' + filename] = (notice / filename).read_bytes()
for name in ('LICENSE', 'THIRD-PARTY-NOTICES.md', 'docs/PRIVACY.md'):
    payload[name] = (root / name).read_bytes()
for path in (root / 'app').rglob('*'):
    if not path.is_file() or path.suffix not in {'.py', '.cjs', '.js', '.html', '.css', '.json', '.txt'}:
        continue
    name = path.relative_to(root).as_posix()
    if name.startswith('app/F47/private/') or (name.startswith('app/F47/papers/') and name != 'app/F47/papers/list.json'):
        raise ValueError('Private content: '+name)
    data = path.read_bytes()
    if name.endswith('.py'):
        compile(data, name, 'exec')
    payload[name] = data
for path in (root / '题库').glob('*.json'):
    payload['demo/'+path.name] = path.read_bytes()
hashes = {name: hashlib.sha256(data).hexdigest() for name, data in sorted(payload.items())}
with zipfile.ZipFile(target, 'w', zipfile.ZIP_DEFLATED) as archive:
    archive.writestr('README.md', (root / 'packaging/NATIVE-INSTALL.md').read_bytes())
    archive.writestr('manage.py', (root / 'packaging/manage.py').read_bytes())
    archive.writestr('files.json', json.dumps(hashes, ensure_ascii=False))
    for name, data in sorted(payload.items()):
        archive.writestr('payload/'+name, data)
with zipfile.ZipFile(target) as archive:
    assert archive.testzip() is None
print(target.name, hashlib.sha256(target.read_bytes()).hexdigest(), len(payload))
