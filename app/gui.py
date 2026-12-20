"""Windows GUI bootstrap for the private practice server."""
import os,sys,runpy
from pathlib import Path
if __name__=='__main__':
    try:
        runpy.run_path(str(Path(__file__).resolve().with_name('service.py')),run_name='__main__')
    except Exception as exc:
        if os.name!='nt' or '--no-browser' in sys.argv:raise
        import ctypes
        ctypes.windll.user32.MessageBoxW(None,'无法启动练习室。请检查是否已完整解压、文件夹是否可写。\n'+str(exc),'知行 · C 语言练习室',16)

