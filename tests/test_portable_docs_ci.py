"""Exercise the Linux decision with disposable Git objects, not a mocked file list."""
import os
import subprocess
import sys
import tempfile
import textwrap
import unittest
from pathlib import Path

from tests.test_portable_arm_ci import WORKFLOWS, workflow


class DocsCI(unittest.TestCase):
    def test_native_gates(self) -> None:
        proof = ("github.event_name == 'pull_request' && needs.changes.result == 'success' "
                 "&& needs.changes.outputs.scope == 'docs'")
        for name in WORKFLOWS:
            text = workflow(name)
            self.assertIn("  changes:\n    if: github.event_name == 'pull_request'\n"
                          "    uses: ./.github/workflows/docs-only.yml", text)
            self.assertIn('    needs: changes\n    if: ${{ !cancelled()', text)
            if name == 'cross-platform':
                self.assertIn("scope:\n          - ${{ " + proof + " && 'docs' || 'full' }}", text)
                for runner in ('windows-2025', 'macos-15-intel'):
                    self.assertIn(f'- os: {runner}\n            scope: docs', text)
                self.assertNotIn('- os: ubuntu', text)
            else:
                self.assertIn('if: ${{ !cancelled() && !(' + proof + ') }}', text)

    def git(self, *args: str, data: bytes = b'') -> str:
        return subprocess.check_output(['git', *args], cwd=self.root, env=self.env,
                                       input=data).decode().strip()

    def snapshot(self, *parents: str) -> str:
        links = [arg for parent in parents for arg in ('-p', parent)]
        return self.git('commit-tree', self.git('write-tree'), *links, '-m', 'fixture')

    def setUp(self) -> None:
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.env = {key: os.environ[key] for key in ('PATH', 'SYSTEMROOT') if key in os.environ}
        self.env.update(HOME=str(self.root), GIT_CONFIG_NOSYSTEM='1',
                        GIT_AUTHOR_NAME='Fixture', GIT_COMMITTER_NAME='Fixture',
                        GIT_AUTHOR_EMAIL='test@example.invalid', GIT_COMMITTER_EMAIL='test@example.invalid')
        self.git('init', '-q')
        self.blob = self.git('hash-object', '-w', '--stdin', data=b'text')
        self.git('update-index', '--add', '--cacheinfo', f'100644,{self.blob},app.py')
        self.base = self.snapshot()
        self.git('update-index', '--add', '--cacheinfo', f'100644,{self.blob},README.md')

    def classify(self, head: str = '', *, missing: bool = False, override: tuple[str, str] | None = None) -> str:
        head = head or self.snapshot(self.base)
        merge = self.snapshot(self.base, head)
        self.git('update-ref', 'HEAD', merge)
        if missing:
            (self.root / '.git/objects' / head[:2] / head[2:]).rename(self.root / 'missing')
        output = self.root / 'output'
        output.write_bytes(b'')
        env = dict(self.env, GITHUB_OUTPUT=str(output), GITHUB_SHA=merge, BASE=self.base, HEAD_SHA=head,
                   GITHUB_BASE_REF='integration/v3-cross-platform', GITHUB_EVENT_NAME='pull_request')
        if override:
            env[override[0]] = override[1]
        code = textwrap.dedent(workflow('docs-only').split("<<'PY'\n")[1].split('\n          PY')[0])
        subprocess.run([sys.executable, '-I', '-S', '-c', code], cwd=self.root, env=env, check=True)
        return output.read_text().strip()

    def test_regular_docs(self) -> None:
        self.assertEqual(self.classify(), 'scope=docs')
        self.base = self.snapshot(self.base)
        blob = self.git('hash-object', '-w', '--stdin', data=b'edited')
        self.git('update-index', '--cacheinfo', f'100644,{blob},README.md')
        self.assertEqual(self.classify(), 'scope=docs')

    def test_mixed_and_odd_paths(self) -> None:
        paths = ['docs/UPDATES.md', 'docs/DESKTOP-NOTICES.md', 'docs/new.md', 'tools/a.py',
                 '.github/workflows/test.yml', 'README.md.bak', 'docs/a b.md']
        if os.name == 'posix':
            paths.extend(['README.md\nother.md', 'README.md\t'])
        for path in paths:
            with self.subTest(path=path):
                self.git('update-index', '--add', '--cacheinfo', f'100644,{self.blob},{path}')
                self.assertEqual(self.classify(), 'scope=full')
                self.git('update-index', '--force-remove', path)

    def test_rename_from_code(self) -> None:
        self.git('update-index', '--force-remove', 'app.py')
        self.assertEqual(self.classify(), 'scope=full')

    def test_empty_mode_type_and_deletion(self) -> None:
        self.base = self.snapshot(self.base)
        self.assertEqual(self.classify(), 'scope=full')
        for mode in ('100755', '120000'):
            self.git('update-index', '--cacheinfo', f'{mode},{self.blob},README.md')
            self.assertEqual(self.classify(), 'scope=full')
        self.git('update-index', '--force-remove', 'README.md')
        self.assertEqual(self.classify(), 'scope=full')

    def test_bad_event_or_history(self) -> None:
        for key, value in [('BASE', '--all'), ('HEAD_SHA', 'f' * 40), ('GITHUB_SHA', self.base),
                           ('GITHUB_EVENT_NAME', 'push'), ('GITHUB_BASE_REF', 'main')]:
            self.assertEqual(self.classify(override=(key, value)), 'scope=full')
        (self.root / '.git/shallow').write_bytes(self.base.encode() + b'\n')
        self.assertEqual(self.classify(), 'scope=full')

    def test_missing_head_object(self) -> None:
        self.assertEqual(self.classify(missing=True), 'scope=full')

    def test_ambiguous_merge_bases(self) -> None:
        left = self.snapshot(self.base)
        self.git('update-index', '--force-remove', 'README.md')
        right = self.snapshot(self.base)
        self.base = self.snapshot(left, right)
        self.git('update-index', '--add', '--cacheinfo', f'100644,{self.blob},README.md')
        head = self.snapshot(right, left)
        self.assertEqual(len(self.git('merge-base', '--all', self.base, head).splitlines()), 2)
        self.assertEqual(self.classify(head), 'scope=full')
