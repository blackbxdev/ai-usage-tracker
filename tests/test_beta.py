import json
import os
import tempfile
import unittest
from dataclasses import replace
from pathlib import Path
from unittest.mock import Mock, patch

from ai_usage_tracker import config
from ai_usage_tracker.updates import beta, helper, keyless, recovery, release, verification, versions
from ai_usage_tracker.updates.transaction import Health
from ai_usage_tracker.updates.transaction_store import Switch
from tools import beta as pipeline

SHA = 'a' * 40


class Beta(unittest.TestCase):
    def test_numeric_and_final(self):
        self.assertLess(versions.order('v2.3.0-beta.9'), versions.order('v2.3.0-beta.10'))
        self.assertLess(versions.order('v2.3.0-beta.10'), versions.order('v2.3.0'))
        for tag in ('v2.3.0-beta.0', 'v2.3.0-beta.01', 'v2.3.0-dev', '../v2.3.0'):
            with self.assertRaises(ValueError):
                versions.order(tag)

    def test_preferences(self):
        prefs = config.validate_config({'version': 1, 'updates': {'channel': 'beta'}})['updates']
        self.assertEqual((prefs['interval_hours'], prefs['beta_hours']), (24, 1))

    def test_only_current_merged_sha(self):
        self.enterContext(patch.dict(os.environ, GITHUB_SHA=SHA, GITHUB_REF='refs/heads/develop',
                                     GITHUB_REPOSITORY=beta.REPO, GITHUB_EVENT_NAME='push', GITHUB_RUN_ATTEMPT='1'))
        self.enterContext(patch.object(release, 'git', return_value=SHA.encode()))
        head = {'object': {'sha': SHA}}
        merged = dict(merged_at='today', merge_commit_sha=SHA, base=dict(ref='develop', repo=dict(full_name=beta.REPO)))
        self.enterContext(patch.object(pipeline, 'api', side_effect=[head, [], head, [merged], {'object': {'sha': 'b'*40}}]))
        with self.assertRaises(ValueError):
            pipeline.approved()
        self.assertEqual(pipeline.approved(), SHA)
        with self.assertRaises(ValueError):
            pipeline.approved()

    def test_isolated_identity(self):
        with patch.object(keyless, 'dependencies', return_value=(Path('/fake'), b'root')), patch.object(
                keyless.subprocess, 'run') as run:
            keyless.verify_beta(b'data', b'proof', SHA)
        args = run.call_args.args[0]
        for token in (keyless.BETA_IDENTITY, 'refs/heads/develop', beta.REPO, 'push', SHA, keyless.ISSUER):
            self.assertIn(token, args)
        self.assertNotIn(keyless.IDENTITY, args)

    def test_panel_badge_only_on_beta(self):
        from ai_usage_tracker.ui import strip
        renderer = strip.StripRenderer()
        appearance = config.default_config()['appearance']
        with patch.object(strip, 'VERSION', '2.3.0'):
            baseline = renderer.render({}, appearance)
        with patch.object(strip, 'VERSION', '2.3.0-beta.1'):
            badge = renderer.render({}, appearance)
        self.assertGreater(badge.width, baseline.width)
        # Antialiased glyphs need not contain a fully opaque pixel on every runner.
        amber = (246, 211, 45)
        self.assertFalse(any(p[:3] == amber and p[3] for p in baseline.getdata()))
        suffix = badge.crop((baseline.width, 0, badge.width, badge.height))
        self.assertTrue(any(p[:3] == amber and p[3] >= 128 for p in suffix.getdata()))


class RoundTrip(unittest.TestCase):
    def setUp(self):
        self.root = root = Path(self.enterContext(tempfile.TemporaryDirectory())).resolve()
        self.enterContext(patch.dict(os.environ, XDG_CONFIG_HOME=str(root / 'config'), XDG_STATE_HOME=str(root / 'state')))
        config.save_config({'version': 1, 'updates': {'channel': 'beta'}, 'appearance': {'font_size': 17}})
        self.stable = root / 'releases' / helper.TAG
        self.stable.parent.mkdir(0o700)
        self.stable.mkdir(0o700)
        files = {'ai_usage_tracker/version.py': f"VERSION = '{helper.VERSION}'\n".encode(),
                 'ai_usage_tracker/__main__.py': b'pass\n'}
        verification._stage(bytearray(release.archive(files)), self.stable)
        helper.seal(self.stable)
        (root / 'current').symlink_to(self.stable.relative_to(root))
        (root / 'bootstrap/ai_usage_tracker/updates').mkdir(parents=True)
        (root / 'bootstrap/ai_usage_tracker/updates/recovery.py').touch()
        with open(root / 'policy', 'xb', opener=lambda name, flags: os.open(name, flags, 0o600)) as policy:
            policy.write(keyless.POLICY)
        with patch.object(release, 'source_files', side_effect=lambda sha: files.copy()), \
                patch.object(release, 'git', return_value=b'Example change'):
            self.build, self.data = pipeline.package(SHA, '10')
            self.assertEqual((self.build, self.data), pipeline.package(SHA, '10'))
        self.service = Mock(spec=helper.UserService)
        self.service.clean.side_effect = helper.UserService(root).clean
        self.service.dependencies.return_value = True
        self.service.start.side_effect = [Health(self.build.tag, True), Health(helper.TAG, True)]
        self.proof = self.enterContext(patch.object(keyless, 'verify_beta'))
        feed = json.dumps([pipeline.encode(self.build.encode()), pipeline.encode(b'meta')]).encode()
        assets = {'latest.json': feed, self.build.artifact: self.data, self.build.artifact + '.sigstore.json': b'proof'}
        self.fetch = self.enterContext(patch.object(beta, 'fetch', side_effect=lambda name, limit: assets[name]))

    def install(self):
        return helper.execute(self.root, self.service, self.build.tag, commit=SHA)

    def test_reviewed_target(self) -> None:
        self.assertEqual(self.build.tag, 'v2.4.0-beta.10')
        with patch.object(pipeline, 'VERSION', '2.4.0'), self.assertRaises(ValueError):
            pipeline.package(SHA, '11')

    def test_failed_return_restores_preference(self) -> None:
        self.install()
        self.service.start.side_effect = [TimeoutError(), Health(self.build.tag, True)]
        self.assertEqual(recovery.restore(self.root, self.service, helper.TAG).outcome, 'rolled_back')
        self.assertEqual(helper.before_start(self.root).name, self.build.tag)
        self.assertEqual(config.load_config()['updates']['channel'], 'beta')

    def test_preflight_failure_never_saves(self) -> None:
        self.install()
        self.service.dependencies.return_value = False
        with patch.object(config, 'save_config') as save:
            self.assertEqual(recovery.restore(self.root, self.service, helper.TAG).outcome, 'manual')
            save.assert_not_called()

    def test_interrupted_return_at_boot(self) -> None:
        self.install()
        self.service.start.side_effect = KeyboardInterrupt
        with self.assertRaises(KeyboardInterrupt):
            recovery.restore(self.root, self.service, helper.TAG)
        self.assertEqual(config.load_config()['updates']['channel'], 'stable')
        self.assertEqual(helper.before_start(self.root).name, self.build.tag)
        self.assertEqual(config.load_config()['updates']['channel'], 'beta')

    def test_interrupted_return_preserves_prior_stable_choice(self) -> None:
        self.install()
        config.save_config({'version': 1})
        self.service.start.side_effect = KeyboardInterrupt
        with self.assertRaises(KeyboardInterrupt):
            recovery.restore(self.root, self.service, helper.TAG)
        self.service.start.side_effect = [Health(self.build.tag, True)]
        self.assertEqual(helper.Transaction(self.root, self.service).recover().outcome, 'rolled_back')
        self.assertEqual(config.load_config()['updates']['channel'], 'stable')

    def test_restore_broken_beta_offline(self):
        self.assertEqual(self.install().outcome, 'installed')
        self.proof.assert_any_call(self.build.encode(), b'meta', SHA)
        self.proof.assert_any_call(self.data, b'proof', SHA)
        active = helper.before_start(self.root)
        self.assertEqual(active.name, self.build.tag)
        (active / 'ai_usage_tracker/__main__.py').unlink()
        self.fetch.side_effect = AssertionError('offline')
        self.assertEqual(recovery.restore(self.root, self.service, 'v1.0.0').outcome, 'manual')
        self.assertEqual(recovery.restore(self.root, self.service, helper.TAG).outcome, 'installed')
        self.assertEqual(helper.before_start(self.root), self.stable)
        settings = config.load_config()
        self.assertEqual(settings['appearance']['font_size'], 17)
        self.assertEqual(settings['updates']['channel'], 'stable')

    def test_tampered_stable_refused(self):
        self.assertEqual(self.install().outcome, 'installed')
        (self.stable / 'ai_usage_tracker/__main__.py').write_bytes(b'changed')
        self.assertEqual(recovery.restore(self.root, self.service, helper.TAG).outcome, 'manual')
        self.service.stop.assert_called_once()

    def test_failed_restart(self):
        self.service.start.side_effect = [TimeoutError(), Health(helper.TAG, True)]
        self.assertEqual(self.install().outcome, 'rolled_back')
        self.assertEqual(helper.before_start(self.root), self.stable)

    def test_wrong_confirmation_or_signature(self):
        self.assertEqual(helper.execute(self.root, self.service, self.build.tag, commit='b'*40).outcome, 'manual')
        self.proof.side_effect = [None, ValueError('bad proof')]
        self.assertEqual(self.install().outcome, 'manual')
        self.service.stop.assert_not_called()

    def test_publish_contract(self):
        responses = [{'object': {'sha': SHA}}, *[{'sha': str(i)} for i in range(5)]]
        with patch.object(pipeline, 'api', side_effect=responses) as api, patch.object(
                pipeline, 'approved', return_value=SHA), patch.object(pipeline.subprocess, 'run') as publish:
            pipeline.publish(self.build, self.data, (b'meta', b'proof'))
        self.assertIn('repos/' + beta.REPO + '/git/refs/heads/beta-feed', publish.call_args.args[0])
        self.assertIn('force=false', publish.call_args.args[0])
        tree = json.loads(api.call_args_list[4].args[1])['tree']
        self.assertEqual([item['path'] for item in tree], ['latest.json', self.build.artifact,
                                                         self.build.artifact + '.sigstore.json'])
        import base64
        blobs = [base64.b64decode(json.loads(call.args[1])['content']) for call in api.call_args_list[1:4]]
        self.fetch.side_effect = blobs
        self.assertEqual(beta.latest(), self.build)
        self.assertEqual(beta.artifact(self.build), self.data)

    def test_schema_and_channel(self):
        for changes in [dict(channel='stable'), dict(schema=2), dict(ref='refs/heads/main'), dict(repository='other')]:
            with self.assertRaises(ValueError):
                replace(self.build, **changes)
        with self.assertRaises(ValueError):
            self.build.verify(self.data + b'x', b'proof')
        with self.assertRaises(ValueError):
            Switch(self.build.tag, helper.TAG)
        config.save_config({'version': 1})
        self.assertEqual(self.install().outcome, 'manual')
        self.fetch.assert_not_called()
