import hashlib
import io
import json
import os
import tarfile
import tempfile
import unittest
from dataclasses import replace
from pathlib import Path
from unittest.mock import patch

from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
from cryptography.hazmat.primitives.serialization import Encoding, PublicFormat

from ai_usage_tracker.updates import verification as verify


def archive(*entries: tuple[str, bytes]) -> bytes:
    output = io.BytesIO()
    with tarfile.open(fileobj=output, mode='w', format=tarfile.USTAR_FORMAT) as tar:
        for name, kind in entries:
            member = tarfile.TarInfo(name)
            member.type = kind
            member.mode = 0o7777
            if member.isfile():
                member.size = 4
            if kind in (tarfile.SYMTYPE, tarfile.LNKTYPE):
                member.linkname = '../outside'
            tar.addfile(member, io.BytesIO(b'test'))
    return output.getvalue()


class VerificationTests(unittest.TestCase):
    def setUp(self) -> None:
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory())) / 'releases'
        self.root.mkdir(0o700)
        self.signer = Ed25519PrivateKey.from_private_bytes(bytes(range(32)))
        pin = self.signer.public_key().public_bytes(Encoding.Raw, PublicFormat.Raw)
        self.enterContext(patch.object(verify, '_PUBLIC_KEY', pin))
        self.enterContext(patch.object(verify, 'VERSION', '1.9.0'))
        self.tag = 'v1.10.0'
        self.data = archive(('ai_usage_tracker', tarfile.DIRTYPE), ('ai_usage_tracker/__main__.py', tarfile.REGTYPE))

    def bundle(self, data: bytes, **changes: str | int | float) -> verify.ReleaseBundle:
        name = f'ai-usage-tracker-{self.tag}.tar'
        fields = dict(repository='blackbxdev/ai-usage-tracker', tag=self.tag, artifact=name,
                      size=len(data), sha256=hashlib.sha256(data).hexdigest())
        raw = json.dumps(fields | changes).encode()
        return verify.ReleaseBundle(raw, self.signer.sign(raw), name, io.BytesIO(data))

    def reject(self, bundle: verify.ReleaseBundle) -> None:
        with self.assertRaises(verify.VerificationError):
            verify.verify_and_stage(self.tag, bundle, self.root)
        self.assertEqual(list(self.root.iterdir()), [])

    def test_stages_only_private_regular_files(self) -> None:
        result = verify.verify_and_stage(self.tag, self.bundle(self.data), self.root)
        self.assertEqual(result.tag, self.tag)
        self.assertEqual(result.directory, self.root / self.tag)
        self.assertEqual(result.directory.stat().st_mode & 0o7777, 0o700)
        file = result.directory / 'ai_usage_tracker/__main__.py'
        self.assertEqual(file.read_bytes(), b'test')
        self.assertEqual(file.stat().st_mode & 0o7777, 0o600)

    def test_syncs_tree_before_publication_then_releases_parent(self) -> None:
        target = self.root / self.tag
        synced: list[int] = []
        sync = os.fsync

        def observe(fd: int) -> None:
            inode = os.fstat(fd).st_ino
            self.assertEqual(target.exists(), inode == self.root.stat().st_ino)
            sync(fd)
            synced.append(inode)

        data = archive(('ai_usage_tracker/ui/main.py', tarfile.REGTYPE))
        with patch('os.fsync', side_effect=observe):
            verify.verify_and_stage(self.tag, self.bundle(data), self.root)
        ui = target / 'ai_usage_tracker/ui'
        paths = [ui / 'main.py', ui, ui.parent, target, self.root]
        self.assertEqual(synced, [path.stat().st_ino for path in paths])
        self.assertEqual(ui.parent.stat().st_mode & 0o7777, 0o700)

    def test_fsync_failure_before_publish_cleans_temporary_tree(self) -> None:
        for successful in range(3):
            with self.subTest(successful=successful), patch('os.fsync', side_effect=[None] * successful + [OSError]):
                self.reject(self.bundle(self.data))

    def test_failed_parent_sync_reports_failure_without_deleting_published_files(self) -> None:
        with patch('os.fsync', side_effect=[None, None, None, OSError]), self.assertRaises(verify.VerificationError):
            verify.verify_and_stage(self.tag, self.bundle(self.data), self.root)
        self.assertEqual((self.root / self.tag / 'ai_usage_tracker/__main__.py').read_bytes(), b'test')

    def test_never_replaces_even_an_empty_existing_target(self) -> None:
        target = self.root / self.tag
        target.mkdir(0o700)
        original = target.stat().st_ino
        with self.assertRaises(verify.VerificationError):
            verify.verify_and_stage(self.tag, self.bundle(self.data), self.root)
        self.assertEqual(list(self.root.iterdir()), [target])
        self.assertEqual(target.stat().st_ino, original)
        self.assertEqual(list(target.iterdir()), [])

    def test_missing_or_wrong_pin(self) -> None:
        for key in (None, b'short', bytes(range(32))):
            with self.subTest(key=key), patch.object(verify, '_PUBLIC_KEY', key):
                self.reject(self.bundle(self.data))

    def test_authentication_precedes_artifact_read(self) -> None:
        bundle = self.bundle(self.data)
        for invalid in (replace(bundle, signature=b''), replace(bundle, signature=bytes(64)),
                        replace(bundle, manifest=b' ' + bundle.manifest),
                        replace(bundle, artifact='another.tar')):
            self.reject(invalid)
            self.assertEqual(bundle.stream.tell(), 0)

    def test_signed_field_mismatches(self) -> None:
        for changes in (dict(repository='other/ai-usage-tracker'), dict(tag='v2.0.0'),
                        dict(artifact='other.tar'), dict(size=True), dict(size=0),
                        dict(size=float(len(self.data))), dict(size=2**32),
                        dict(sha256='0' * 64), dict(public_key='untrusted')):
            with self.subTest(changes=changes):
                self.reject(self.bundle(self.data, **changes))

    def test_ambiguous_or_malformed_manifest(self) -> None:
        bundle = self.bundle(self.data)
        for raw in (b'{"tag":"old",' + bundle.manifest[1:], b'[]', b'\xff', b' ' * 4097):
            self.reject(replace(bundle, manifest=raw, signature=self.signer.sign(raw)))

    def test_requires_newer_stable_confirmation(self) -> None:
        for self.tag in ('v1.9.0', 'v1.8.0', 'v1.10.0-rc1', 'v01.10.0'):
            with self.subTest(tag=self.tag):
                self.reject(self.bundle(self.data))

    def test_exact_size_and_digest_before_staging(self) -> None:
        bundle = self.bundle(self.data)
        for data in (self.data[:-1], self.data + b'long', b'x' + self.data[1:]):
            stream = io.BytesIO(data)
            with patch.object(tempfile, 'mkdtemp', side_effect=AssertionError):
                self.reject(replace(bundle, stream=stream))
            self.assertLessEqual(stream.tell(), len(self.data) + 1)

    def test_unsafe_members_remove_partial_tree(self) -> None:
        for entry in (('../outside', b'0'), ('/absolute', b'0'), ('a/../b', b'0'),
                      ('a\\b', b'0'), ('a//b', b'0'), ('first', b'0'), ('first/child', b'0'),
                      ('link', b'1'), ('link', b'2'), ('device', b'3'), ('fifo', b'6'),
                      ('extension', b'x'), ('sparse', b'S')):
            with self.subTest(entry=entry):
                self.reject(self.bundle(archive(('first', b'0'), entry)))

    def test_empty_truncated_corrupt_or_concatenated_archive(self) -> None:
        for data in (archive(), self.data[:1536], b'x' + self.data[1:], self.data * 2):
            self.reject(self.bundle(data))

    def test_member_limit(self) -> None:
        with patch.object(verify, '_MAX_MEMBERS', 1):
            self.reject(self.bundle(self.data))

    def test_refuses_shared_parent(self) -> None:
        self.root.chmod(0o777)
        self.reject(self.bundle(self.data))
