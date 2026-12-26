"""Windows x64 AppContainer launcher for the isolated Office lab (CPython 3.12)."""

import ctypes as c
import shutil
import subprocess
import sys
import uuid
from contextlib import ExitStack, contextmanager
from ctypes import wintypes as w
from pathlib import Path
from tempfile import TemporaryDirectory

k = c.WinDLL("kernel32", use_last_error=True)
adv = c.WinDLL("advapi32", use_last_error=True)
userenv = c.WinDLL("userenv", use_last_error=True)
P = c.c_void_p
D = w.DWORD
S = c.c_size_t


def bind(lib, name, result, *types):
    fn = getattr(lib, name)
    fn.argtypes, fn.restype = types, result
    return fn


def check(ok):
    if not ok:
        raise c.WinError(c.get_last_error())


close = bind(k, "CloseHandle", w.BOOL, P)
free = bind(k, "LocalFree", P, P)
new_profile = bind(
    userenv,
    "CreateAppContainerProfile",
    c.c_long,
    w.LPCWSTR,
    w.LPCWSTR,
    w.LPCWSTR,
    P,
    D,
    P,
)
delete_profile = bind(userenv, "DeleteAppContainerProfile", c.c_long, w.LPCWSTR)
free_sid = bind(adv, "FreeSid", P, P)
init = bind(k, "InitializeProcThreadAttributeList", w.BOOL, P, D, D, P)
update = bind(k, "UpdateProcThreadAttribute", w.BOOL, P, D, S, P, S, P, P)
delete = bind(k, "DeleteProcThreadAttributeList", None, P)
create = bind(
    k,
    "CreateProcessW",
    w.BOOL,
    w.LPCWSTR,
    w.LPWSTR,
    P,
    P,
    w.BOOL,
    D,
    P,
    w.LPCWSTR,
    P,
    P,
)
open_token = bind(adv, "OpenProcessToken", w.BOOL, P, D, P)
info = bind(adv, "GetTokenInformation", w.BOOL, P, D, P, D, P)
equal = bind(adv, "EqualSid", w.BOOL, P, P)
resume = bind(k, "ResumeThread", D, P)
terminate = bind(k, "TerminateProcess", w.BOOL, P, D)


class Startup(c.Structure):
    _fields_ = [
        ("size", D),
        ("reserved", P),
        ("desktop", P),
        ("title", P),
        ("geometry", D * 7),
        ("flags", D),
        ("show", w.WORD),
        ("unused", w.WORD),
        ("extra", P),
        ("stdin", P),
        ("stdout", P),
        ("stderr", P),
        ("attributes", P),
    ]


class Process(c.Structure):
    _fields_ = [("process", P), ("thread", P), ("pid", D), ("tid", D)]


class Capabilities(c.Structure):
    _fields_ = [("sid", P), ("groups", P), ("count", D), ("reserved", D)]


def verify(process, expected):
    token = P()
    check(open_token(process, 8, c.byref(token)))
    try:

        def read(kind, value):
            count = D()
            check(info(token, kind, c.byref(value), c.sizeof(value), c.byref(count)))
            return value

        # TokenIsAppContainer, TokenAppContainerSid, TokenCapabilities
        if (
            read(29, D()).value != 1
            or not same_sid(read(31, (P * 32)()), expected)
            or read(30, (D * 256)())[0] != 0
        ):
            raise PermissionError("转换进程令牌不符合隔离要求")
    finally:
        close(token)


def same_sid(buffer, expected):
    return buffer[0] and equal(buffer[0], expected)


class Security(c.Structure):
    _fields_ = [("size", D), ("descriptor", P), ("inherit", w.BOOL)]


@contextmanager
def staging():
    stringify = bind(adv, "ConvertSidToStringSidW", w.BOOL, P, P)
    parse = bind(
        adv,
        "ConvertStringSecurityDescriptorToSecurityDescriptorW",
        w.BOOL,
        w.LPCWSTR,
        D,
        P,
        P,
    )
    mkdir = bind(k, "CreateDirectoryW", w.BOOL, w.LPCWSTR, P)
    with ExitStack() as stack:
        root = Path(stack.enter_context(TemporaryDirectory())).resolve()
        sid = P()
        name = "ReportsLab." + uuid.uuid4().hex
        status = new_profile(name, name, name, None, 0, c.byref(sid))
        if status != 0:
            raise OSError(f"无法生成隔离身份 {status & 0xFFFFFFFF:x}")

        def cleanup():
            if delete_profile(name) != 0:
                raise OSError(f"未能释放临时隔离身份 {name}")

        stack.callback(cleanup)
        stack.callback(free_sid, sid)
        text = w.LPWSTR()
        check(stringify(sid, c.byref(text)))
        stack.callback(free, text)
        sd = P()
        check(
            parse(
                f"D:(A;OICI;FA;;;OW)(A;OICI;FA;;;SY)(A;OICI;GRGX;;;{text.value})",
                1,
                c.byref(sd),
                None,
            )
        )
        stack.callback(free, sd)
        sa = Security(c.sizeof(Security), sd)
        folder = root / "office"
        check(mkdir(str(folder), c.byref(sa)))
        yield folder, sid.value


def staged_command(folder, args, env):
    from .office import FONT, GUARD, NODE, PACKAGE, SCRIPT

    mapping = {
        str(p): str(folder / p.name)
        for p in (NODE, FONT, SCRIPT, GUARD, PACKAGE.parent.parent)
    }
    command = []
    for arg in args:
        for original, staged in mapping.items():
            arg = arg.replace(original, staged)
        command.append(arg)
    command.insert(2, f"--allow-fs-read={folder}")
    environment = dict(env)
    for key in ("LOCALAPPDATA", "APPDATA", "TEMP", "TMP", "USERPROFILE"):
        environment[key] = str(folder)
    return command[0], subprocess.list2cmdline(command), str(folder), environment


@contextmanager
def renderer(args, env, job):
    from .office import FONT, GUARD, NODE, PACKAGE, SCRIPT

    with staging() as (folder, sid):
        for source in (NODE, FONT, SCRIPT, GUARD):
            shutil.copyfile(source, folder / source.name)
        modules = PACKAGE.parent.parent
        for source in (PACKAGE, modules / "zod"):
            shutil.copytree(
                source,
                folder / "node_modules" / source.relative_to(modules),
                copy_function=shutil.copyfile,
            )
        exe, line, cwd, environment = staged_command(folder, args, env)
        with ContainerProcess(
            line,
            executable=exe,
            job=job,
            sid=sid,
            cwd=cwd,
            env=environment,
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            stderr=subprocess.DEVNULL,
        ) as child:
            yield child


def launch(args, cwd, env, handles, sid, job):
    with ExitStack() as stack:
        length = S()
        count = 3
        init(None, count, 0, c.byref(length))
        attrs = c.create_string_buffer(length.value)
        check(init(attrs, count, 0, c.byref(length)))
        stack.callback(delete, attrs)
        # Exact inherited handles, no capabilities, and atomic Job membership.
        values = [
            (0x20002, (P * 3)(*handles)),
            (0x20009, Capabilities(sid)),
            (0x2000D, P(job)),
        ]
        for code, value in values:
            check(update(attrs, 0, code, c.byref(value), c.sizeof(value), None, None))
        si = Startup(
            size=c.sizeof(Startup),
            flags=0x100,
            stdin=handles[0],
            stdout=handles[1],
            stderr=handles[2],
            attributes=c.addressof(attrs),
        )
        pi = Process()
        block = c.create_unicode_buffer(
            "".join(f"{name}={value}\0" for name, value in sorted(env.items())) + "\0"
        )
        line = c.create_unicode_buffer(args)
        flags = 0x8000000 | 0x80000 | 0x400 | 4  # hidden, extended, Unicode, suspended
        check(
            create(
                str(Path(cwd) / "node.exe"),
                line,
                None,
                None,
                True,
                flags,
                block,
                cwd,
                c.byref(si),
                c.byref(pi),
            )
        )
        stack.callback(close, pi.thread)
        try:
            verify(pi.process, sid)
            check(resume(pi.thread) != 0xFFFFFFFF)
        except BaseException:
            terminate(pi.process, 1)
            close(pi.process)
            raise
        return pi


class ContainerProcess(subprocess.Popen):
    def __init__(self, args, *, job, sid, **kwargs):
        self.job, self.sid = job, sid
        super().__init__(args, **kwargs)

    def _execute_child(
        self,
        args,
        executable,
        preexec_fn,
        close_fds,
        pass_fds,
        cwd,
        env,
        startupinfo,
        creationflags,
        shell,
        p2cread,
        p2cwrite,
        c2pread,
        c2pwrite,
        errread,
        errwrite,
        *unused,
    ):
        try:
            if (
                shell
                or not close_fds
                or executable != str(Path(cwd) / "node.exe")
                or not self.job
            ):
                raise ValueError("不允许替代命令")
            sys.audit("subprocess.Popen", executable, args, cwd, env)
            pi = launch(
                args,
                cwd,
                env,
                [int(p2cread), int(c2pwrite), int(errwrite)],
                self.sid,
                self.job,
            )
            self._handle = subprocess.Handle(pi.process)
            self.pid = pi.pid
            self._child_created = True
        finally:
            self._close_pipe_fds(
                p2cread, p2cwrite, c2pread, c2pwrite, errread, errwrite
            )
