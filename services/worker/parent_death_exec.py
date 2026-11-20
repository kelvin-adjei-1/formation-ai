"""Exec a command that should not outlive its parent process."""
import ctypes
import os
import signal
import sys

PR_SET_PDEATHSIG = 1


def main():
    if len(sys.argv) < 3:
        raise ValueError("Expected a parent PID and command.")
    expected_parent = int(sys.argv[1])
    command = sys.argv[2:]
    if os.getppid() != expected_parent:
        raise RuntimeError("Parent exited before the command was started.")

    libc = ctypes.CDLL(None, use_errno=True)
    if libc.prctl(PR_SET_PDEATHSIG, signal.SIGKILL, 0, 0, 0) != 0:
        error = ctypes.get_errno()
        raise OSError(error, os.strerror(error))
    if os.getppid() != expected_parent:
        raise RuntimeError("Parent exited while the command was starting.")
    os.execvpe(command[0], command, os.environ)


if __name__ == "__main__":
    main()
