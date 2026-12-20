"""Prepare minimal judge inputs and tool copies within the local workspace."""
from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager
from pathlib import Path
import os
import shutil
import stat
import subprocess
import tempfile
import threading

from windows_sandbox import Sandbox, SandboxUnavailable, network_services

WORKSPACE = Path(__file__).resolve().parents[1] / 'workspace'
LOCK = threading.Lock()
TOOLS = {}
CACHE = None
DENIED = '安全评测未完成，未判分。'
MEMORY = {'c': 256, 'cpp': 256, 'py': 256, 'js': 512, 'java': 768}


def close():
    global CACHE
    with LOCK:
        close_cache()


def close_cache():
    global CACHE
    if CACHE:
        CACHE.cleanup()
        CACHE = None
        TOOLS.clear()


def plain(path):
    info = path.lstat()
    return not (info.st_file_attributes & stat.FILE_ATTRIBUTE_REPARSE_POINT)


def copy_file(source, target):
    if not plain(source) or not source.is_file():
        raise SandboxUnavailable('隔离工具或编译产物不是普通文件。')
    shutil.copyfile(source, target)


def copy_tree(source, dest):
    # Copy contents, never the toolchain ACL or any reparse point.
    if not plain(source):
        raise SandboxUnavailable('隔离工具目录不能为重解析点。')
    dest.mkdir()
    pending = []
    for folder, dirs, files in os.walk(source):
        folder = Path(folder)
        dirs[:] = [name for name in dirs if plain(folder / name)]
        target = dest / folder.relative_to(source)
        for name in dirs:
            (target / name).mkdir()
        for name in files:
            item = folder / name
            if plain(item):
                pending.append((item, target / name))
    with ThreadPoolExecutor(max_workers=8) as workers:
        for _ in workers.map(lambda pair: shutil.copyfile(*pair), pending):
            pass


def stage(lang, tool, env):
    global CACHE
    cache_key = ('msvc' if lang in ('c', 'cpp') else lang, str(tool))
    if cache_key in TOOLS:
        return TOOLS[cache_key]
    if CACHE is None:
        CACHE = tempfile.TemporaryDirectory(prefix='.judge-tools-', dir=WORKSPACE)
        try:
            Sandbox.private_root(Path(CACHE.name))
        except BaseException:
            close_cache()
            raise
    with_path = Path(tempfile.mkdtemp(prefix='tool-', dir=CACHE.name))
    variables = {}
    try:
        if lang in ('c', 'cpp'):
            src = Path(tool)
            if src.name.lower() != 'cl.exe':
                raise SandboxUnavailable('当前 Windows 沙箱仅支持 MSVC C/C++ 编译器。')
            copy_tree(src.parent, with_path / 'bin')
            isolated = str(with_path / 'bin' / 'cl.exe')
            for key in ('INCLUDE', 'LIB'):
                sources = [Path(p) for p in dict.fromkeys(env.get(key, '').split(os.pathsep)) if p]
                if not sources:
                    raise SandboxUnavailable('未找到 MSVC 或 Windows SDK 所需的头文件和库。')
                targets = []
                for i, folder in enumerate(sources):
                    if not folder.is_absolute() or not folder.is_dir():
                        continue
                    target = with_path / f'{key.lower()}{i}'
                    copy_tree(folder, target)
                    targets.append(str(target))
                if not targets:
                    raise SandboxUnavailable(f'MSVC 缺少 {key} 目录。')
                variables[key] = os.pathsep.join(targets)
        elif lang == 'clangd':
            src = Path(tool)
            binary = with_path / 'bin'
            binary.mkdir()
            copy_file(src, binary / src.name)
            for dll in src.parent.glob('*.dll'):
                copy_file(dll,binary / dll.name)
            resource = src.parent.parent / 'lib' / 'clang'
            if resource.is_dir() and plain(resource):
                (with_path / 'lib').mkdir()
                copy_tree(resource, with_path / 'lib' / 'clang')
            isolated = str(binary / src.name)
        elif lang == 'java':
            src = Path(tool[0])
            jdk = src.parent.parent
            for name in ('bin', 'conf', 'lib'):
                copy_tree(jdk / name, with_path / name)
            java = with_path / 'bin' / 'java.exe'
            javac = with_path / 'bin' / 'javac.exe'
            isolated = (str(java), [str(javac), '-J-Xmx128m', '-J-XX:-UsePerfData'])
        else:
            src = Path(tool)
            copy_file(src, with_path / src.name)
            if lang == 'py':
                for item in src.parent.iterdir():
                    if item == src or not item.is_file() or item.suffix.lower() not in ('.dll', '.zip', '.pyd', '._pth'):
                        continue
                    if item.suffix == '._pth':
                        # The bundled embeddable runtime loads its standard library by ZIP.
                        (with_path / item.name).write_text('python313.zip\n.\n', encoding='ascii')
                    else:
                        copy_file(item, with_path / item.name)
            isolated = str(with_path / src.name)
        TOOLS[cache_key] = with_path, isolated, variables
        return TOOLS[cache_key]
    except BaseException:
        shutil.rmtree(with_path)
        raise


@contextmanager
def session(lang, tool, env):
    with LOCK:
        try:
            network_services()
            root, isolated, variables = stage(lang, tool, env)
            box = Sandbox()
            try:
                box.acl(root)
                with tempfile.TemporaryDirectory(prefix='.judge-case-', dir=WORKSPACE) as td:
                    Sandbox.private_root(td)
                    build = Path(td) / 'build'
                    run = Path(td) / 'run'
                    build.mkdir()
                    run.mkdir()
                    box.acl(build, writable=True)
                    box.acl(run)
                    # GetTempPath2 may add the AppContainer package suffix even with TMP set.
                    (build / 'Packages' / box.name.lower() / 'AC' / 'Temp').mkdir(parents=True)
                    yield box, isolated, variables, build, run
            finally:
                try:
                    box.icacls([str(box.system / 'icacls.exe'), str(root), '/remove:g', box.principal])
                finally:
                    box.close()
        except SandboxUnavailable as ex:
            raise SandboxUnavailable(DENIED + str(ex)) from ex
        except (AttributeError, OSError, subprocess.SubprocessError) as ex:
            raise SandboxUnavailable(DENIED + str(ex)) from ex


def freeze(lang, build, run, source, artifact):
    # Only the interpreter source or ordinary compiler artifacts cross phases.
    if lang == 'java':
        files = [p for p in build.iterdir() if p.suffix == '.class']
    elif artifact:
        files = [artifact]
    else:
        files = [build / source]
    if len(files) > 256 or sum(path.lstat().st_size for path in files) > 32 << 20:
        raise SandboxUnavailable('编译产物超过安全评测的大小或数量限制。')
    for path in files:
        copy_file(path, run / path.name)



@contextmanager
def assist(executable, compiler, env):
    with LOCK:
        root, isolated, _ = stage('clangd', executable, {})
        include = []
        kit = None
        if compiler and Path(compiler).name.lower() == 'cl.exe':
            kit, _, variables = stage('c',compiler,env)
            include = variables['INCLUDE'].split(os.pathsep)
    box = Sandbox()
    try:
        box.acl(root)
        if kit:
            box.acl(kit)
        with tempfile.TemporaryDirectory(prefix='.judge-assist-', dir=WORKSPACE) as td:
            Sandbox.private_root(td)
            box.acl(td)
            yield box, isolated, Path(td), include
    finally:
        try:
            if kit:
                box.icacls([str(box.system / 'icacls.exe'), str(kit), '/remove:g', box.principal])
            box.icacls([str(box.system / 'icacls.exe'), str(root), '/remove:g', box.principal])
        finally:
            box.close()


def remove_build_area(build, run):
    root = run.parent
    expected = root / 'build'
    if build != expected or build.resolve(strict=True) != expected or not plain(build):
        raise SandboxUnavailable('无法验证编译临时目录。')
    # The runtime shares the profile for this judge. Retire its writable compile
    # area before starting the first test, including via sibling paths.
    shutil.rmtree(build)
