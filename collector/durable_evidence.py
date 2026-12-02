import os
from pathlib import Path


def sync_directory(path):
    fd = os.open(path, os.O_RDONLY | os.O_DIRECTORY)
    try:
        os.fsync(fd)
    finally:
        os.close(fd)


def write_evidence(path, payload):
    path = Path(path)
    with path.open("xb") as handle:
        handle.write(payload)
        handle.flush()
        os.fsync(handle.fileno())
    sync_directory(path.parent)
    if path.read_bytes() != payload:
        raise OSError("EVIDENCE_READBACK_MISMATCH")


def replace_record(path, payload):
    path = Path(path)
    temp = path.with_suffix(".tmp")
    # A leftover temporary record is evidence, not disposable state.
    write_evidence(temp, payload)
    os.replace(temp, path)
    sync_directory(path.parent)
