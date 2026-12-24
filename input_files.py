"""Bounded regular-file reads for explicitly selected, read-only CLI inputs."""
import os
from pathlib import Path
import stat


def read_bounded(source, limit):
    """Reject special files before opening; permit ordinary symlinks to files.

    This bounds bytes and detects ordinary replacements or edits, not filesystem
    latency or hostile concurrent mutation. POSIX nonblocking open also prevents
    FIFO waits after path replacement.
    """
    if type(limit) is not int or limit < 0:
        raise ValueError('invalid input byte limit')
    target = Path(source)
    info = target.stat()
    identity = ('st_dev', 'st_ino', 'st_size', 'st_mtime_ns')
    def changed(first, second, fields=identity):
        return any(getattr(first, field) != getattr(second, field) for field in fields)
    if not stat.S_ISREG(info.st_mode):
        raise ValueError('input source must be a regular file')
    if info.st_size > limit:
        raise ValueError('input exceeds byte limit')
    def bounded_open(path, flags):
        return os.open(path, flags | getattr(os, 'O_NONBLOCK', 0))
    with open(source, 'rb', opener=bounded_open) as stream:
        opened = os.fstat(stream.fileno())
        if not stat.S_ISREG(opened.st_mode):
            raise ValueError('input source must be a regular file')
        if opened.st_size > limit:
            raise ValueError('input exceeds byte limit')
        if changed(info, opened):
            raise ValueError('input source changed before reading')
        raw = stream.read(limit + 1)
        if len(raw) > limit:
            raise ValueError('input exceeds byte limit')
        observed = os.fstat(stream.fileno())
        # Compare ctime only between like observations (Windows path and
        # descriptor observations may differ in their ctime semantics).
        if len(raw) != opened.st_size or changed(opened, observed, (*identity, 'st_ctime_ns')):
            raise ValueError('input source changed during reading')
    after = target.stat()
    if not stat.S_ISREG(after.st_mode) or changed(info, after, (*identity, 'st_ctime_ns')):
        raise ValueError('input source changed during reading')
    return raw
