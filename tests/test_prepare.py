import hashlib
import json
import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from tools import prepare

SHA = 'a' * 40
TAG = prepare.TAG


class Prepare(unittest.TestCase):
    def setUp(self):
        home = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.event = home / 'event'
        self.event.write_text(json.dumps(dict(inputs=dict(commit=SHA, tag=TAG))))
        self.enterContext(patch.dict(os.environ, GITHUB_EVENT_NAME='workflow_dispatch',
                                     GITHUB_EVENT_PATH=str(self.event), GITHUB_REF='refs/heads/main',
                                     GITHUB_REPOSITORY=prepare.REPO, GITHUB_ACTOR='blackbxdev',
                                     GITHUB_RUN_ATTEMPT='1', GITHUB_TRIGGERING_ACTOR='blackbxdev',
                                     GITHUB_SHA=SHA, GITHUB_OUTPUT=str(home / 'output')))
        self.enterContext(patch.object(prepare.release, 'git', return_value=SHA.encode()))
        self.api = self.enterContext(patch.object(prepare, 'api'))
        self.verify = self.enterContext(patch.object(prepare.keyless, 'verify'))

    def test_dispatch(self):
        self.assertEqual(prepare.approved(), SHA)
        for field in ('REF', 'REPOSITORY', 'ACTOR', 'TRIGGERING_ACTOR', 'RUN_ATTEMPT', 'EVENT_NAME', 'SHA'):
            with self.subTest(field=field), patch.dict(os.environ, {'GITHUB_' + field: 'other'}):
                with self.assertRaises(ValueError):
                    prepare.approved()

    def test_input_mismatch(self):
        for sha, tag in [(SHA, 'v1.0.0'), (SHA, TAG + '\nother'), ('b' * 40, TAG)]:
            self.event.write_text(json.dumps(dict(inputs=dict(commit=sha, tag=tag))))
            with self.assertRaises(ValueError):
                prepare.prepare('check')
        self.api.assert_not_called()

    def test_collision_or_stale(self):
        for rows in [([{}],), ([], [{'tag_name': TAG}]), ([], [], {'object': {'sha': 'other'}})]:
            self.api.side_effect = rows
            with self.assertRaises(ValueError):
                prepare.available(SHA)
        self.assertTrue(all(len(c.args) == 1 for c in self.api.call_args_list))

    def test_bad_proof(self):
        self.verify.side_effect = ValueError
        with self.assertRaises(ValueError):
            prepare.draft(SHA, b'archive', b'invalid')
        self.api.assert_not_called()

    def test_verified_draft_only(self):
        assets = {}
        archive = prepare.release.archive({'ai_usage_tracker/version.py': f"VERSION = '{TAG[1:]}'\n".encode()})
        manifest = prepare.release.manifest_bytes(TAG, archive)

        def github(path, data=None, *, upload=False):
            if data is None:
                return {'object': {'sha': SHA}} if path == 'git/ref/heads/main' else []
            self.verify.assert_called_with(manifest, b'proof', commit=SHA)
            if path == 'git/refs':
                self.assertEqual(json.loads(data), dict(ref='refs/tags/' + TAG, sha=SHA))
                return dict(ref='refs/tags/' + TAG, object=dict(sha=SHA))
            if path == 'releases':
                self.assertIs(json.loads(data)['draft'], True)
                return dict(id=1, draft=True, assets=[], tag_name=TAG)
            self.assertTrue(upload and path.startswith('releases/1/assets?name='))
            name = path.split('=')[1]
            assets[name] = data
            return dict(name=name, state='uploaded', size=len(data), digest='sha256:' + hashlib.sha256(data).hexdigest())

        self.api.side_effect = github
        with (patch.object(prepare.release, 'package', return_value=archive),
              patch.object(prepare, 'sign', return_value=b'proof')):
            prepare.prepare('sign')
            os.environ['PROOF'] = Path(os.environ['GITHUB_OUTPUT']).read_text().strip().split('=', 1)[1]
            prepare.prepare('draft')
        name = f'ai-usage-tracker-{TAG}.tar'
        self.assertEqual(assets, {name: archive, name + '.json': manifest, name + '.sigstore.json': b'proof'})
