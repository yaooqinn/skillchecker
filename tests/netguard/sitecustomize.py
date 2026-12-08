"""The tests' network guard: socket.getaddrinfo of a name, and a socket connect to an address,
that is not loopback fail. conftest.py applies it to every test and puts this directory on
PYTHONPATH, so Python imports this module at the start of each Python process a test starts
with its environment, which then gets the guard too. A process started with `python -I`, `-E`
or `-S` skips PYTHONPATH or sitecustomize, and runs without it."""
import ipaddress
import socket


def _loopback(host) -> bool:
    if host in (None, "localhost"):
        return True
    try:
        return ipaddress.ip_address(str(host).split("%")[0]).is_loopback
    except ValueError:
        return False


def install(setattr=setattr) -> None:
    """Replace socket.getaddrinfo, socket.socket.connect and connect_ex with guarded ones, through
    `setattr` (a test passes monkeypatch.setattr, which undoes it)."""
    real_getaddrinfo = socket.getaddrinfo
    real_connect, real_connect_ex = socket.socket.connect, socket.socket.connect_ex

    def getaddrinfo(host, *args, **kwargs):
        if not _loopback(host):
            raise OSError(f"test guard: no lookup of {host}")
        return real_getaddrinfo(host, *args, **kwargs)

    def guarded(real):
        def connect(self, address):
            if self.family in (socket.AF_INET, socket.AF_INET6) and not _loopback(address[0]):
                raise OSError(f"test guard: no connection to {address[0]}")
            return real(self, address)
        return connect

    setattr(socket, "getaddrinfo", getaddrinfo)
    setattr(socket.socket, "connect", guarded(real_connect))
    setattr(socket.socket, "connect_ex", guarded(real_connect_ex))


def _run_the_hidden_sitecustomize() -> None:
    """Python imports only the first sitecustomize on sys.path: run the one this one hides, such
    as a coverage or tracing hook, so the guard adds to the child's startup instead of replacing
    it."""
    import importlib.machinery
    import importlib.util
    import os
    import sys

    def key(path):
        return os.path.normcase(os.path.abspath(path or os.curdir))

    here = key(os.path.dirname(__file__))
    rest = [p for p in sys.path if key(p) != here]
    spec = importlib.machinery.PathFinder.find_spec("sitecustomize", rest)
    if spec is not None:
        spec.loader.exec_module(importlib.util.module_from_spec(spec))


# At a child's start Python imports this as sitecustomize; conftest.py imports it by another name.
if __name__ == "sitecustomize":
    install()
    _run_the_hidden_sitecustomize()
