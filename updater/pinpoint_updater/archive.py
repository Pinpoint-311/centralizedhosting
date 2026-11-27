"""Encrypted town archives (``.ppa``), written before a decommission removes
anything (docs/design/regional-operations.md, Part 2).

Plaintext: one tar stream whose first member is ``manifest.json`` (sha256 and
size of every other member), then the members (``db.dump`` from ``pg_dump
-Fc``, ``env``, ``release.lock``, ``uploads.tar``).

Ciphertext: AES-256-GCM in 1 MiB chunks, so neither writing nor verifying
holds the archive in memory (the service runs under ``MemoryMax=1G``)::

    header  = b"PPA1" | 0x01 | nonce_prefix (7 random bytes)        12 bytes
    record  = len(ciphertext) (4 bytes, big endian) | ciphertext     per chunk
    nonce_i = nonce_prefix | i (4 bytes, big endian) | last (0x00 / 0x01)
    aad     = header

Each chunk is authenticated with its position and whether it is the last, so
a truncated, reordered or extended file fails to decrypt (the STREAM
construction). The key is 32 bytes from ``archive_key_file``.

The AEAD is ``cryptography``'s ``AESGCM`` (imported when first needed). Tests
hand in another object with the same ``encrypt(nonce, data, aad)`` /
``decrypt(nonce, data, aad)`` shape.
"""

from __future__ import annotations

import hashlib
import io
import json
import os
import re
import stat
import tarfile
from dataclasses import dataclass
from datetime import date, datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Callable, Iterable, Optional

MAGIC = b"PPA1"
VERSION = b"\x01"
HEADER_LEN = 12
CHUNK = 1 << 20
TAG_LEN = 16
SUFFIX = ".ppa"
META_SUFFIX = ".json"
MANIFEST = "manifest.json"
FORMAT = "pinpoint-archive/1"
NAME_RE = re.compile(r"^([a-z0-9][a-z0-9_-]{0,62})-(\d{8}T\d{6}Z)\.ppa$")


class ArchiveError(RuntimeError):
    """The archive could not be written, read or verified."""


AeadFactory = Callable[[bytes], Any]


def default_aead(key: bytes):
    try:
        from cryptography.hazmat.primitives.ciphers.aead import AESGCM
    except ImportError:
        raise ArchiveError("AES-GCM needs the 'cryptography' package, which is not installed in the "
                           "updater's environment; nothing was removed") from None
    return AESGCM(key)


def read_key(path: Path) -> bytes:
    """32 raw bytes, or 64 hex characters (``openssl rand -hex 32``). Refused
    when every user on the host could read it."""
    try:
        st = os.stat(path)
        raw = Path(path).read_bytes()
    except OSError as exc:
        raise ArchiveError(f"cannot read archive_key_file {path}: {exc.strerror}") from None
    if st.st_mode & 0o007:
        raise ArchiveError(f"archive_key_file {path} is accessible to every user on the host "
                           f"(mode {stat.filemode(st.st_mode)}); chmod 600")
    if len(raw) == 32:
        return raw
    text = raw.strip()
    if len(text) == 64 and re.fullmatch(rb"[0-9a-fA-F]{64}", text):
        return bytes.fromhex(text.decode())
    raise ArchiveError(f"archive_key_file {path} must hold 32 random bytes (or 64 hex characters)")


def _nonce(prefix: bytes, counter: int, last: bool) -> bytes:
    if counter >= 2 ** 32:
        raise ArchiveError("archive too large")
    return prefix + counter.to_bytes(4, "big") + (b"\x01" if last else b"\x00")


class _EncryptingWriter(io.RawIOBase):
    """A write-only file object: plaintext in, chunked AES-GCM records out."""

    def __init__(self, out, aead, prefix: bytes):
        self.out = out
        self.aead = aead
        self.prefix = prefix
        self.header = MAGIC + VERSION + prefix
        self.buf = bytearray()
        self.counter = 0
        self.done = False
        out.write(self.header)

    def writable(self) -> bool:
        return True

    def write(self, data) -> int:
        self.buf += data
        while len(self.buf) > CHUNK:  # keep at least one byte back for the final chunk
            self._emit(bytes(self.buf[:CHUNK]), last=False)
            del self.buf[:CHUNK]
        return len(data)

    def _emit(self, plain: bytes, last: bool) -> None:
        ct = self.aead.encrypt(_nonce(self.prefix, self.counter, last), plain, self.header)
        self.out.write(len(ct).to_bytes(4, "big") + ct)
        self.counter += 1

    def finish(self) -> None:
        if not self.done:
            self._emit(bytes(self.buf), last=True)
            self.buf.clear()
            self.done = True


class _DecryptingReader(io.RawIOBase):
    """A read-only file object over a ``.ppa``: authenticated plaintext out."""

    def __init__(self, src, aead):
        self.src = src
        self.aead = aead
        self.header = src.read(HEADER_LEN)
        if len(self.header) != HEADER_LEN or self.header[:4] != MAGIC or self.header[4:5] != VERSION:
            raise ArchiveError("not a Pinpoint archive (bad header)")
        self.prefix = self.header[5:]
        self.counter = 0
        self.buf = b""
        self.ended = False

    def readable(self) -> bool:
        return True

    def _next(self) -> None:
        head = self.src.read(4)
        if len(head) != 4:
            raise ArchiveError("archive is truncated")
        size = int.from_bytes(head, "big")
        if size < TAG_LEN or size > CHUNK + TAG_LEN:
            raise ArchiveError("archive record has an impossible size")
        ct = self.src.read(size)
        if len(ct) != size:
            raise ArchiveError("archive is truncated")
        for last in (False, True):
            try:
                plain = self.aead.decrypt(_nonce(self.prefix, self.counter, last), ct, self.header)
            except Exception:
                continue
            self.counter += 1
            self.buf += plain
            if last:
                self.ended = True
                if self.src.read(1):
                    raise ArchiveError("data after the final archive record")
            return
        raise ArchiveError("archive does not decrypt (wrong key, or the file was altered)")

    def readinto(self, b) -> int:
        while not self.buf and not self.ended:
            self._next()
        n = min(len(b), len(self.buf))
        b[:n] = self.buf[:n]
        self.buf = self.buf[n:]
        return n

    def drain(self) -> None:
        """Read (and authenticate) to the final record."""
        while not self.ended:
            self._next()
            self.buf = b""


def _sha256(path: Path) -> tuple[str, int]:
    h = hashlib.sha256()
    size = 0
    with open(path, "rb") as fh:
        for block in iter(lambda: fh.read(CHUNK), b""):
            h.update(block)
            size += len(block)
    return h.hexdigest(), size


def utc_stamp(now: Optional[datetime] = None) -> str:
    return (now or datetime.now(timezone.utc)).strftime("%Y%m%dT%H%M%SZ")


def archive_name(slug: str, stamp: str) -> str:
    return f"{slug}-{stamp}{SUFFIX}"


def _open_private(path: Path, mode: int = 0o600):
    fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW, mode)
    os.fchmod(fd, mode)
    return os.fdopen(fd, "wb")


def write_archive(path: Path, members: Iterable[tuple[str, Path]], aead, *, info: dict) -> dict:
    """Encrypt ``members`` ((arcname, file) pairs) into ``path`` (created,
    0600, never overwritten). Returns the manifest."""
    members = list(members)
    files = {}
    for arcname, src in members:
        if arcname == MANIFEST or "/" in arcname or arcname in files:
            raise ArchiveError(f"bad archive member name {arcname!r}")
        digest, size = _sha256(src)
        files[arcname] = {"sha256": digest, "size": size}
    manifest = {"format": FORMAT, **info, "files": files}
    blob = json.dumps(manifest, sort_keys=True, indent=1).encode()
    try:
        out = _open_private(path)
    except OSError as exc:
        raise ArchiveError(f"cannot create {path}: {exc.strerror}") from None
    try:
        with out:
            writer = _EncryptingWriter(out, aead, os.urandom(7))
            with tarfile.open(fileobj=writer, mode="w|", format=tarfile.PAX_FORMAT) as tar:
                ti = tarfile.TarInfo(MANIFEST)
                ti.size, ti.mode = len(blob), 0o600
                tar.addfile(ti, io.BytesIO(blob))
                for arcname, src in members:
                    ti = tarfile.TarInfo(arcname)
                    ti.size, ti.mode = files[arcname]["size"], 0o600
                    with open(src, "rb") as fh:
                        tar.addfile(ti, fh)
            writer.finish()
            out.flush()
            os.fsync(out.fileno())
    except BaseException:
        try:
            os.unlink(path)
        except FileNotFoundError:
            pass
        raise
    return manifest


def _walk(path: Path, aead, out_dir: Optional[Path] = None) -> dict:
    """Decrypt ``path``, check every member against the manifest, optionally
    extracting members into ``out_dir``. Returns the manifest."""
    try:
        src = open(path, "rb")
    except OSError as exc:
        raise ArchiveError(f"cannot read {path}: {exc.strerror}") from None
    with src:
        reader = _DecryptingReader(src, aead)
        manifest = None
        seen = {}
        try:
            with tarfile.open(fileobj=reader, mode="r|") as tar:
                for ti in tar:
                    if not ti.isfile() or "/" in ti.name or ti.name in seen or ti.name.startswith("."):
                        raise ArchiveError(f"unexpected archive member {ti.name[:80]!r}")
                    fh = tar.extractfile(ti)
                    if manifest is None:
                        if ti.name != MANIFEST or ti.size > CHUNK:
                            raise ArchiveError("the archive does not start with its manifest")
                        manifest = json.loads(fh.read())
                        if manifest.get("format") != FORMAT or not isinstance(manifest.get("files"), dict):
                            raise ArchiveError("unknown archive manifest")
                        continue
                    h = hashlib.sha256()
                    size = 0
                    sink = _open_private(out_dir / ti.name) if out_dir is not None else None
                    try:
                        for block in iter(lambda: fh.read(CHUNK), b""):
                            h.update(block)
                            size += len(block)
                            if sink is not None:
                                sink.write(block)
                    finally:
                        if sink is not None:
                            sink.close()
                    seen[ti.name] = {"sha256": h.hexdigest(), "size": size}
        except tarfile.TarError as exc:
            raise ArchiveError(f"archive content is not a valid tar stream: {exc}") from None
        except ValueError as exc:  # json
            raise ArchiveError(f"archive manifest is not valid JSON: {exc}") from None
        reader.drain()
    if manifest is None:
        raise ArchiveError("the archive is empty")
    if seen != manifest["files"]:
        bad = sorted(set(seen) ^ set(manifest["files"]) |
                     {k for k in seen if k in manifest["files"] and seen[k] != manifest["files"][k]})
        raise ArchiveError(f"archive does not match its manifest: {', '.join(bad)}")
    return manifest


def verify_archive(path: Path, aead) -> dict:
    return _walk(Path(path), aead)


def extract_archive(path: Path, aead, out_dir: Path) -> dict:
    """Decrypt and verify into ``out_dir`` (an existing, empty, private
    directory): manifest.json plus each member, all 0600."""
    out_dir = Path(out_dir)
    manifest = _walk(Path(path), aead, out_dir)
    with _open_private(out_dir / MANIFEST) as fh:
        fh.write(json.dumps(manifest, sort_keys=True, indent=1).encode())
    return manifest


# --------------------------------------------------------------------------- retention

@dataclass
class Kept:
    ref: str
    kept_until: str


def write_meta(path: Path, meta: dict) -> None:
    with _open_private(Path(str(path) + META_SUFFIX)) as fh:
        fh.write(json.dumps(meta, sort_keys=True, indent=1).encode() + b"\n")


def kept_until(path: Path, archive_days: int) -> Optional[date]:
    """From the sidecar ``<name>.ppa.json``; without one, from the time in the
    file name plus ``archive_days``. None when neither can be read."""
    meta = Path(str(path) + META_SUFFIX)
    try:
        value = json.loads(meta.read_text()).get("kept_until")
        return date.fromisoformat(value)
    except (OSError, ValueError, TypeError, AttributeError):
        pass
    m = NAME_RE.match(path.name)
    if not m:
        return None
    created = datetime.strptime(m.group(2), "%Y%m%dT%H%M%SZ").date()
    return created + timedelta(days=archive_days)


def prune(archive_dir: Path, today: date, archive_days: int, *, dry_run: bool = False) -> dict:
    """Delete archives whose kept_until is before ``today`` (and their
    sidecars). Only regular files named like an archive are touched."""
    removed, kept, skipped = [], [], []
    try:
        entries = sorted(Path(archive_dir).iterdir())
    except FileNotFoundError:
        return {"removed": [], "kept": [], "skipped": []}
    for path in entries:
        if not path.name.endswith(SUFFIX):
            continue
        if not NAME_RE.match(path.name) or path.is_symlink() or not path.is_file():
            skipped.append(path.name)
            continue
        until = kept_until(path, archive_days)
        if until is None:
            skipped.append(path.name)
            continue
        if until < today:
            if not dry_run:
                path.unlink()
                try:
                    Path(str(path) + META_SUFFIX).unlink()
                except FileNotFoundError:
                    pass
            removed.append({"ref": path.name, "kept_until": until.isoformat()})
        else:
            kept.append({"ref": path.name, "kept_until": until.isoformat()})
    return {"removed": removed, "kept": kept, "skipped": skipped}
