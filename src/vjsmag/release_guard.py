"""Process-lifetime network and dispatch denial for trusted synthetic probes."""

import sys


def install_offline_guard() -> None:
    """Deny network endpoints and process dispatch in this isolated trusted-code demo."""
    denied = ("socket.", "subprocess.", "os.exec", "os.spawn", "os.posix_spawn", "ctypes.dlopen")
    process_events = {"os.fork", "os.forkpty", "os.system", "os.startfile"}

    def policy(event: str, _args: tuple) -> None:
        if event.startswith(denied) or event in process_events:
            raise PermissionError("offline_release_demo_io_denied")

    sys.addaudithook(policy)
