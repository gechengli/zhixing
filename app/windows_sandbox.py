"""Windows AppContainer launcher for untrusted code. All launches are fail-closed."""
import ctypes as ct
from ctypes import wintypes as w
from contextlib import ExitStack, contextmanager
import msvcrt
import os
from pathlib import Path
import secrets
import subprocess
import threading
import time

P = ct.c_void_p
DWORD = w.DWORD
SIZE = ct.c_size_t
K = ct.WinDLL('kernel32', use_last_error=True)
A = ct.WinDLL('advapi32', use_last_error=True)
U = ct.WinDLL('userenv', use_last_error=True)


def api(dll, name, result, *args):
    proc = getattr(dll, name)
    proc.restype = result
    proc.argtypes = args
    return proc


def require(result):
    if not result:
        raise ct.WinError(ct.get_last_error())
    return result


class Startup(ct.Structure):
    _fields_ = [('cb', DWORD), ('reserved', w.LPWSTR), ('desktop', w.LPWSTR),
                ('title', w.LPWSTR), ('position', DWORD * 8), ('show', w.WORD),
                ('reserved_size', w.WORD), ('reserved_data', P),
                ('stdin', P), ('stdout', P), ('stderr', P), ('attributes', P)]


class Process(ct.Structure):
    _fields_ = [('handle', P), ('thread', P), ('pid', DWORD), ('tid', DWORD)]


class Capabilities(ct.Structure):
    _fields_ = [('sid', P), ('capabilities', P), ('count', DWORD), ('reserved', DWORD)]


class JobLimits(ct.Structure):
    _fields_ = [('process_time', ct.c_int64), ('job_time', ct.c_int64), ('flags', DWORD),
                ('working_set_min', SIZE), ('working_set_max', SIZE), ('active', DWORD),
                ('affinity', SIZE), ('priority', DWORD), ('scheduling', DWORD),
                ('io', ct.c_uint64 * 6), ('process_memory', SIZE), ('job_memory', SIZE),
                ('peak_process', SIZE), ('peak_job', SIZE)]


close = api(K, 'CloseHandle', w.BOOL, P)
local_free = api(K, 'LocalFree', P, P)
free_sid = api(A, 'FreeSid', P, P)
sid_string = api(A, 'ConvertSidToStringSidW', w.BOOL, P, P)
equal_sid = api(A, 'EqualSid', w.BOOL, P, P)
create_profile = api(U, 'CreateAppContainerProfile', ct.c_long, w.LPCWSTR, w.LPCWSTR,
                     w.LPCWSTR, P, DWORD, P)
delete_profile = api(U, 'DeleteAppContainerProfile', ct.c_long, w.LPCWSTR)
profile_path = api(U, 'GetAppContainerFolderPath', ct.c_long, w.LPCWSTR, P)
create_job = api(K, 'CreateJobObjectW', P, P, w.LPCWSTR)
set_job = api(K, 'SetInformationJobObject', w.BOOL, P, ct.c_int, P, DWORD)
assign_job = api(K, 'AssignProcessToJobObject', w.BOOL, P, P)
initialize = api(K, 'InitializeProcThreadAttributeList', w.BOOL, P, DWORD, DWORD, P)
attribute = api(K, 'UpdateProcThreadAttribute', w.BOOL, P, DWORD, SIZE, P, SIZE, P, P)
delete_attributes = api(K, 'DeleteProcThreadAttributeList', None, P)
create = api(K, 'CreateProcessW', w.BOOL, w.LPCWSTR, w.LPWSTR, P, P, w.BOOL,
             DWORD, P, w.LPCWSTR, P, P)
resume = api(K, 'ResumeThread', DWORD, P)
wait = api(K, 'WaitForSingleObject', DWORD, P, DWORD)
terminate = api(K, 'TerminateProcess', w.BOOL, P, DWORD)
exit_code = api(K, 'GetExitCodeProcess', w.BOOL, P, P)
open_token = api(A, 'OpenProcessToken', w.BOOL, P, DWORD, P)
token_info = api(A, 'GetTokenInformation', w.BOOL, P, ct.c_int, P, DWORD, P)
open_scm = api(A, 'OpenSCManagerW', P, w.LPCWSTR, w.LPCWSTR, DWORD)
open_service = api(A, 'OpenServiceW', P, P, w.LPCWSTR, DWORD)
query_service = api(A, 'QueryServiceStatus', w.BOOL, P, P)
close_service = api(A, 'CloseServiceHandle', w.BOOL, P)
system_directory = api(K, 'GetSystemDirectoryW', DWORD, w.LPWSTR, DWORD)
current_process = api(K, 'GetCurrentProcess', P)
mitigation = api(K, 'GetProcessMitigationPolicy', w.BOOL, P, ct.c_int, P, SIZE)


def token_sid(process, kind):
    token, value = P(), P()
    data = ct.create_string_buffer(256)
    size = DWORD()
    require(open_token(process, 8, ct.byref(token)))
    try:
        require(token_info(token, kind, data, len(data), ct.byref(size)))
        require(sid_string(P.from_buffer(data).value, ct.byref(value)))
        try:
            return ct.wstring_at(value)
        finally:
            local_free(value)
    finally:
        close(token)


class SandboxUnavailable(OSError):
    pass


def network_services():
    """Require the Windows filtering engine and firewall to be running."""
    with ExitStack() as stack:
        scm = require(open_scm(None, None, 1))
        stack.callback(close_service, scm)
        for name in ('BFE', 'MpsSvc'):
            handle = require(open_service(scm, name, 4))
            stack.callback(close_service, handle)
            status = (DWORD * 7)()
            require(query_service(handle, status))
            if status[1] != 4:  # SERVICE_RUNNING
                raise SandboxUnavailable('Windows 网络隔离服务未运行。')


def verify_token(process, sid):
    token = P()
    require(open_token(process, 8, ct.byref(token)))
    try:
        size = DWORD()
        enabled = DWORD()
        require(token_info(token, 29, ct.byref(enabled), ct.sizeof(enabled), ct.byref(size)))
        if enabled.value != 1:
            raise SandboxUnavailable('Windows 未创建 AppContainer。')
        data = ct.create_string_buffer(128)
        require(token_info(token, 30, data, len(data), ct.byref(size)))  # TokenCapabilities
        if DWORD.from_buffer(data).value:
            raise SandboxUnavailable('AppContainer 获得了额外权限。')
        require(token_info(token, 31, data, len(data), ct.byref(size)))  # TokenAppContainerSid
        require(equal_sid(P.from_buffer(data).value, sid))
    finally:
        close(token)
    if token_sid(process, 25) != 'S-1-16-4096':  # TokenIntegrityLevel: low integrity
        raise SandboxUnavailable('评测进程未获得低完整性令牌。')
    child = DWORD()
    require(mitigation(process, 13, ct.byref(child), ct.sizeof(child)))
    if not (child.value & 1):
        raise SandboxUnavailable('评测进程的子进程禁令未启用。')


class Sandbox:
    def __init__(self):
        system = ct.create_unicode_buffer(32768)
        require(system_directory(system, len(system)))
        self.system = Path(system.value)
        self.sid = P()
        # A new identity receives no package capabilities or existing loopback exemption.
        self.name = 'Zhixing.Judge.' + secrets.token_hex(20)
        result = create_profile(self.name, 'Zhixing Judge', 'Temporary local judge', None, 0, ct.byref(self.sid))
        if result != 0:
            raise SandboxUnavailable(f'无法建立 Windows AppContainer 配置 (0x{result & 0xffffffff:08x})。')
        try:
            value = P()
            require(sid_string(self.sid, ct.byref(value)))
            try:
                self.principal = '*' + ct.wstring_at(value)
            finally:
                local_free(value)
            require(profile_path(self.principal[1:], ct.byref(value)) == 0)
            try:
                self.profile = Path(ct.wstring_at(value))
            finally:
                local_free(value)
            if not self.profile.is_absolute() or not self.profile.is_dir():
                raise SandboxUnavailable('Windows 隔离配置目录不可用。')
            self.icacls([str(self.system / 'icacls.exe'), str(self.profile), '/deny',
                         self.principal + ':(OI)(CI)(WD,AD,WEA,WA,DE,DC,WDAC,WO)'])
        except BaseException:
            self.close()
            raise

    def close(self):
        if self.sid:
            free_sid(self.sid)
            self.sid = P()
            result = delete_profile(self.name)
            if result != 0:
                raise SandboxUnavailable(f'无法清理 Windows AppContainer 配置 (0x{result & 0xffffffff:08x})。')

    @staticmethod
    def private_root(path):
        system = ct.create_unicode_buffer(32768)
        require(system_directory(system, len(system)))
        acl = [str(Path(system.value) / 'icacls.exe'), str(path)]
        owner = '*' + token_sid(current_process(), 1)
        Sandbox.icacls([*acl, '/grant:r', owner + ':(OI)(CI)F',
                        '*S-1-5-18:(OI)(CI)F', '*S-1-3-4:(OI)(CI)(RC)'])
        Sandbox.icacls([*acl, '/inheritance:r'])

    def acl(self, path, writable=False):
        # Only new, judge-owned directories are passed here, before writing any untrusted source.
        args = [str(self.system / 'icacls.exe'), str(path), '/grant:r',
                self.principal + ':(OI)(CI)' + ('M' if writable else 'RX')]
        self.icacls(args)
        if writable:
            self.icacls([*args[:2], '/setintegritylevel', '(OI)(CI)L'])

    @staticmethod
    def icacls(args):
        result = subprocess.run(args, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE,
                                stderr=subprocess.STDOUT, timeout=10, creationflags=subprocess.CREATE_NO_WINDOW)
        if result.returncode:
            raise SandboxUnavailable('无法设置评测目录隔离权限。')

    def environment(self, folder, extra):
        return dict(SYSTEMROOT=str(self.system.parent), WINDIR=str(self.system.parent),
                    PATH=str(self.system), TEMP=str(folder), TMP=str(folder),
                    USERPROFILE=str(folder), LOCALAPPDATA=str(folder), APPDATA=str(folder), **extra)

    def _create(self, argv, folder, env, stdio):
        caps = Capabilities(self.sid, None, 0, 0)
        handles = (P * 3)(*stdio)
        no_children = DWORD(1)
        values = ((0x20002, handles), (0x20009, caps), (0x2000e, no_children))
        size = SIZE()
        initialize(None, len(values), 0, ct.byref(size))
        attributes = ct.create_string_buffer(size.value)
        require(initialize(attributes, len(values), 0, ct.byref(size)))
        try:
            for kind, value in values:
                require(attribute(attributes, 0, kind, ct.byref(value), ct.sizeof(value), None, None))
            startup = Startup()
            startup.cb = ct.sizeof(startup)
            startup.position[7] = 0x100  # STARTF_USESTDHANDLES
            startup.stdin, startup.stdout, startup.stderr = stdio
            startup.attributes = ct.addressof(attributes)
            block = ct.create_unicode_buffer(''.join(f'{k}={v}\0' for k, v in sorted(env.items())) + '\0')
            command = ct.create_unicode_buffer(subprocess.list2cmdline(argv))
            process = Process()
            flags = 0x00000008 | 0x00080000 | 0x00000400 | 4
            require(create(argv[0], command, None, None, True, flags, block,
                           str(folder), ct.byref(startup), ct.byref(process)))
            return process
        finally:
            delete_attributes(attributes)

    @contextmanager
    def open(self, argv, folder, extra, cpu_seconds, memory, capture_errors=True):
        network_services()
        with ExitStack() as stack:
            def pipe():
                r, w = os.pipe()
                return (stack.enter_context(os.fdopen(r, 'rb', buffering=0)),
                        stack.enter_context(os.fdopen(w, 'wb', buffering=0)))

            child_in, writer = pipe()
            reader, child_out = pipe()
            if capture_errors:
                errors, child_err = pipe()
            else:
                errors, child_err = None, stack.enter_context(open(os.devnull, 'wb', buffering=0))
            child = (child_in, child_out, child_err)
            handles = tuple(msvcrt.get_osfhandle(f.fileno()) for f in child)
            for handle in handles:
                os.set_handle_inheritable(handle, True)
            job = require(create_job(None, None))
            stack.callback(close, job)
            limits = JobLimits()
            limits.flags = 0x2000 | 0x8 | 0x100 | 0x200 | 0x2
            limits.active = 1
            limits.process_time = int(cpu_seconds * 10_000_000)
            limits.process_memory = limits.job_memory = memory
            require(set_job(job, 9, ct.byref(limits), ct.sizeof(limits)))
            process = self._create(argv, folder, self.environment(folder, extra), handles)
            stack.callback(close, process.handle)
            stack.callback(close, process.thread)
            channel = Channel(process.handle, writer, reader, errors)
            try:
                for f in child:
                    f.close()
                verify_token(process.handle, self.sid)
                require(assign_job(job, process.handle))
                if resume(process.thread) == 0xffffffff:
                    require(False)
                yield channel
            finally:
                channel.kill()
                channel.wait(timeout=3)

    def run(self, argv, folder, extra, stdin, seconds, cap, memory):
        start = time.monotonic()
        over = threading.Event()
        buffers = [bytearray(), bytearray()]

        def read(pipe, out):
            with pipe:
                while data := pipe.read(4096):
                    capacity = cap - len(out)
                    out.extend(data[:capacity])
                    if len(data) > capacity:
                        over.set()
                        break

        with self.open(argv, folder, extra, seconds, memory) as process:
            def send():
                try:
                    with process.stdin:
                        data = memoryview(stdin.encode())
                        while data:
                            count = process.stdin.write(data)
                            if not count:
                                break
                            data = data[count:]
                except OSError:
                    pass

            threads = [threading.Thread(target=read, args=(f, b), daemon=True)
                       for f, b in zip((process.stdout, process.stderr), buffers)]
            threads.append(threading.Thread(target=send, daemon=True))
            status = 'OK'
            for thread in threads:
                thread.start()
            while not over.is_set():
                result = wait(process.handle, 10)
                if result == 0:
                    break
                if result != 258:
                    require(False)
                if time.monotonic() - start >= seconds:
                    status = 'TLE'
                    break
            process.kill()
            rc = process.wait(timeout=3)
            for thread in threads:
                thread.join()
        if over.is_set():
            status = 'OLE'
        elif status == 'OK' and rc:
            if rc & 0xffffffff in (0xc0000022, 0xc0000142, 0xc0000135, 0xc000007b, 0xc0000139):
                raise SandboxUnavailable(f'隔离进程无法启动 {Path(argv[0]).name} (0x{rc & 0xffffffff:08x})。')
            status = 'RE'
        return status, buffers, round(1000 * (time.monotonic() - start)), rc



class Channel:
    def __init__(self, handle, stdin, stdout, stderr):
        self.handle, self.stdin, self.stdout, self.stderr = handle, stdin, stdout, stderr

    def kill(self):
        if self.poll() is None:
            terminate(self.handle, 1)

    def poll(self):
        try:
            return self.wait(timeout=0)
        except subprocess.TimeoutExpired:
            return None

    def wait(self, timeout):
        status = wait(self.handle, int(1000 * timeout))
        if status == 258:
            raise subprocess.TimeoutExpired('isolated worker', timeout)
        if status != 0:
            require(False)
        rc = DWORD()
        require(exit_code(self.handle, ct.byref(rc)))
        return ct.c_int32(rc.value).value
