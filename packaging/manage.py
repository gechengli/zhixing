"""Install in a new directory or remove program files while retaining all data."""
import argparse, hashlib, json, os, re, shutil, stat, sys, tempfile
from pathlib import Path, PurePosixPath
kit=Path(__file__).resolve().parent
marker='.zhixing-public-install.json'

def digest(p):
    return hashlib.sha256(p.read_bytes()).hexdigest()

def plain(p):
    for q in (p,*p.parents):
        if q.exists() and (q.lstat().st_file_attributes & stat.FILE_ATTRIBUTE_REPARSE_POINT):
            raise ValueError('目录含重定向')

def inventory():
    data=json.loads((kit/'files.json').read_bytes())
    for key,pin in data.items():
        path=PurePosixPath(key)
        if path.is_absolute() or '..' in path.parts or '\\' in key or ':' in key or not re.fullmatch('[a-f0-9]{64}',pin):
            raise ValueError('清单路径异常')
        if not (key in {'知行.exe','知行.dll','知行.deps.json','知行.runtimeconfig.json','Microsoft.Web.WebView2.Core.dll','Microsoft.Web.WebView2.WinForms.dll','WebView2Loader.dll'} or key.startswith(('app/','demo/','docs/')) or key in {'LICENSE','THIRD-PARTY-NOTICES.md'}):
            raise ValueError('未知文件')
    return data

def main():
    parser=argparse.ArgumentParser()
    parser.add_argument('action',choices=['install','uninstall'])
    parser.add_argument('directory',type=Path)
    args=parser.parse_args()
    root=Path(os.path.abspath(args.directory))
    plain(root)
    if root==Path(root.anchor) or root==kit or kit.is_relative_to(root):
        raise ValueError('请选择独立的安装目录')
    spec=inventory()
    files={n:h for n,h in spec.items() if not n.startswith('demo/') and n!='app/F47/papers/list.json'}
    if args.action=='install':
        if root.exists():raise ValueError('请选择尚未存在的目录')
        root.parent.mkdir(exist_ok=True,parents=True)
        with tempfile.TemporaryDirectory(dir=root.parent) as directory:
            staged=Path(directory)/'program'
            staged.mkdir()
            for n,h in spec.items():
                p=kit/'payload'/n
                plain(p)
                if digest(p)!=h:raise ValueError('文件校验失败 '+n)
                dest=staged/('题库/'+n[5:] if n.startswith('demo/') else n)
                dest.parent.mkdir(exist_ok=True,parents=True)
                shutil.copyfile(p,dest)
            (staged/'workspace').mkdir()
            (staged/marker).write_text(json.dumps(files,ensure_ascii=False),'utf8')
            staged.rename(root)
        print('已安装',root)
    else:
        plain(root/marker)
        if json.loads((root/marker).read_bytes())!=files:
            raise ValueError('请使用对应版本的安装包卸载')
        import _winapi
        plain(root/'workspace/.desktop.lock')
        lock=_winapi.CreateFile(str(root/'workspace/.desktop.lock'),0xc0000000,0,0,4,0,0)
        try:
            for n,h in files.items():
                p=root/n
                plain(p)
                if p.exists() and digest(p)!=h:raise ValueError('请备份修改文件 '+n)
            for n in files:(root/n).unlink(missing_ok=True)
            (root/marker).unlink()
        finally:_winapi.CloseHandle(lock)
        print('已卸载程序，保留题库、试卷、设置、进度和模型',root)
if __name__=='__main__':
    try:main()
    except (ValueError,OSError) as e:sys.exit(str(e))
