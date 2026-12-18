"""Launch a bot worker: bubblewrap when present, restricted subprocess otherwise."""

from __future__ import annotations

import os
import shutil
import sys
from pathlib import Path

import arena

DEFAULT_MEMORY_BYTES = 512 * 1024 * 1024


class SandboxLaunchError(RuntimeError):
    pass


def bwrap_available() -> bool:
    return shutil.which("bwrap") is not None


def arena_package_dir() -> Path:
    return Path(arena.__file__).resolve().parent


def _ro_bind(src: str, dest: str | None = None) -> list[str]:
    if not os.path.exists(src):
        return []
    return ["--ro-bind", src, dest or src]


# Maths libraries on one thread. OpenBLAS (numpy) sizes a buffer per core at import: on a many-core
# machine those do not fit in the bot's address-space cap and `import numpy` dies before act() runs.
# One thread is also all a bot's 150 ms tick should use.
SINGLE_THREAD_MATH_ENV = {
    "OPENBLAS_NUM_THREADS": "1",
    "OMP_NUM_THREADS": "1",
    "MKL_NUM_THREADS": "1",
}


def build_bwrap_command(
    *,
    faction_dir: Path,
    python: str,
    memory_bytes: int = DEFAULT_MEMORY_BYTES,
    extra_env: dict[str, str] | None = None,
) -> list[str]:
    """No network, read-only faction + SDK, tmpfs home, nobody uid."""
    bwrap = shutil.which("bwrap")
    if not bwrap:
        raise SandboxLaunchError("bwrap is not installed")

    sdk_dest = "/sdk/arena"
    bot_dest = "/bot"
    command: list[str] = [
        bwrap,
        "--unshare-net",
        "--unshare-pid",
        "--unshare-ipc",
        "--unshare-uts",
        "--die-with-parent",
        "--new-session",
        "--unshare-user",
        "--uid",
        "65534",
        "--gid",
        "65534",
        "--hostname",
        "arena-bot",
        "--proc",
        "/proc",
        "--dev",
        "/dev",
        "--tmpfs",
        "/tmp",
        "--tmpfs",
        "/home",
        "--tmpfs",
        "/run",
        "--dir",
        "/sdk",
        "--chdir",
        bot_dest,
        "--setenv",
        "HOME",
        "/home",
        "--setenv",
        "TMPDIR",
        "/tmp",
        "--setenv",
        "USER",
        "nobody",
        "--setenv",
        "LOGNAME",
        "nobody",
        "--setenv",
        "PYTHONUNBUFFERED",
        "1",
        "--setenv",
        "PYTHONDONTWRITEBYTECODE",
        "1",
        "--setenv",
        "PYTHONPATH",
        "/sdk:/bot",
        "--setenv",
        "ARENA_FACTION_DIR",
        bot_dest,
        "--setenv",
        "ARENA_SANDBOX",
        "bwrap",
        "--setenv",
        "ARENA_MEMORY_BYTES",
        str(memory_bytes),
    ]
    for source in ("/usr", "/bin", "/lib", "/lib64", "/sbin", "/etc"):
        command.extend(_ro_bind(source))
    # The interpreter may live outside /usr (mise, pyenv, uv, venv). Without this bind the
    # sandbox has no python and every bot dies with "pipe closed" before act() runs.
    for prefix in _python_prefixes(python):
        command.extend(_ro_bind(prefix))
    command.extend(_ro_bind(str(arena_package_dir()), sdk_dest))
    command.extend(_ro_bind(str(faction_dir), bot_dest))

    numpy_root = _numpy_root()
    if numpy_root is not None:
        # Bind the site-packages parent if it lives outside /usr (user install).
        site = str(numpy_root.parent)
        if site not in {"/usr", "/usr/lib", "/usr/local"} and not site.startswith("/usr/"):
            command.extend(_ro_bind(site, site))

    for key, value in {**SINGLE_THREAD_MATH_ENV, **(extra_env or {})}.items():
        command.extend(["--setenv", key, value])

    prlimit = shutil.which("prlimit")
    worker = [python, "-u", "-m", "arena.worker"]
    inner = command + worker
    if prlimit:
        # Do not set nproc here: a tight RLIMIT_NPROC prevents bwrap from
        # creating namespaces ("Resource temporarily unavailable").
        return [prlimit, f"--as={memory_bytes}", "--core=0", "--"] + inner
    return inner


def build_fallback_command(
    *,
    faction_dir: Path,
    python: str,
    memory_bytes: int = DEFAULT_MEMORY_BYTES,
    extra_env: dict[str, str] | None = None,
) -> tuple[list[str], dict[str, str], Path]:
    """Subprocess fallback used when bwrap is missing (CI).

    Still forbids network imports inside the worker via ``arena.restrict``.
    Does **not** isolate the filesystem or the network namespace.
    """
    env = os.environ.copy()
    sdk_parent = str(arena_package_dir().parent)
    pythonpath = os.pathsep.join(
        [sdk_parent, str(faction_dir), env.get("PYTHONPATH", "")]
    ).strip(os.pathsep)
    env["PYTHONPATH"] = pythonpath
    env["PYTHONUNBUFFERED"] = "1"
    env["PYTHONDONTWRITEBYTECODE"] = "1"
    env["ARENA_FACTION_DIR"] = str(faction_dir)
    env["ARENA_SANDBOX"] = "fallback"
    env["ARENA_MEMORY_BYTES"] = str(memory_bytes)
    env["HOME"] = "/tmp"
    env.update(SINGLE_THREAD_MATH_ENV)
    # Hide proxy env so a leaked urllib cannot auto-connect in tests.
    for key in list(env):
        if key.lower().endswith("_proxy") or key in {"HTTP_PROXY", "HTTPS_PROXY", "ALL_PROXY"}:
            env.pop(key, None)
    if extra_env:
        env.update(extra_env)
    return [python, "-u", "-m", "arena.worker"], env, faction_dir


_SYSTEM_ROOTS = ("/usr", "/bin", "/lib", "/lib64", "/sbin", "/etc")


MAX_LINK_HOPS = 16


def interpreter_link_chain(python: str) -> tuple[Path, ...]:
    """The interpreter's path and every symlink hop after it, unresolved: a uv venv's `bin/python` points
    into `cpython-3.14-<platform>`, itself a link to `cpython-3.14.5-<platform>`. Each hop must exist
    inside the sandbox, not only the final file."""
    path = Path(os.path.abspath(shutil.which(python) or python))
    chain = [path]
    while path.is_symlink() and len(chain) < MAX_LINK_HOPS:
        path = Path(os.path.abspath(path.parent / os.readlink(path)))
        chain.append(path)
    return tuple(chain)


def venv_home(prefix: str) -> Path | None:
    """The `home` a venv's pyvenv.cfg names (the base interpreter's bin dir, often through a link)."""
    config = Path(prefix) / "pyvenv.cfg"
    if not config.is_file():
        return None
    for line in config.read_text(encoding="utf-8", errors="replace").splitlines():
        name, separator, value = line.partition("=")
        if separator and name.strip() == "home":
            return Path(value.strip())
    return None


def _python_prefixes(python: str) -> list[str]:
    """Read-only dirs the sandboxed interpreter needs that the system binds don't cover: its prefixes,
    resolved, and the unresolved directories every symlink hop to it goes through."""
    chain = interpreter_link_chain(python)
    candidates = {str(Path(sys.base_prefix).resolve()), str(Path(sys.prefix).resolve()), str(chain[-1].resolve().parent.parent)}
    candidates |= {str(hop.parent.parent) for hop in chain}
    home = venv_home(sys.prefix)
    if home is not None:
        candidates.add(str(home.parent))
    out = []
    for c in sorted(candidates):
        if any(c == r or c.startswith(r + "/") for r in _SYSTEM_ROOTS):
            continue
        if Path(c).is_dir() and not any(c.startswith(o + "/") for o in out):
            out.append(c)
    return out


def _numpy_root() -> Path | None:
    try:
        import numpy  # noqa: WPS433 — optional allowed import

        return Path(numpy.__file__).resolve().parent
    except Exception:
        return None


def default_python() -> str:
    return sys.executable or "python3"
