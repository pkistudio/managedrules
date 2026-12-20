"""Exercise tarball preparation, release gates, safe retries and registry verification."""
import io
import json
from pathlib import Path
import subprocess
import tarfile
import tempfile
import unittest
from unittest.mock import Mock, patch

from scripts.pki_release.npm_package import REGISTRY, pack, verify_archive
from scripts.pki_release.npm_publish import publish, upload

REPO = 'pkistudio/example'
NAME = '@' + REPO
VERSION = '1.2.3'
URL = f'https://github.com/{REPO}/releases/tag/{VERSION}'
PACKAGE = dict(name=NAME, version=VERSION, repository={'url': f'git+https://github.com/{REPO}.git'})
SHA = '1' * 40


def archive(file, manifest=PACKAGE, extra=None):
    with tarfile.open(file, 'w:gz') as out:
        data = json.dumps(manifest).encode()
        member = tarfile.TarInfo('package/package.json')
        member.size = len(data)
        out.addfile(member, io.BytesIO(data))
        if extra is not None:
            out.addfile(extra, io.BytesIO())


class TarballTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.file = self.root / 'package.tgz'

    def test_real_pack_does_not_run_scripts_and_checks_both_lock_versions(self):
        project = self.root / 'app'
        project.mkdir()
        bad_script = 'node -e "process.exit(9)"'
        (project / 'package.json').write_text(json.dumps({**PACKAGE, 'scripts': {'prepack': bad_script}}))
        lock = dict(name=NAME, version=VERSION, packages={'': PACKAGE})
        file = project / 'package-lock.json'
        file.write_text(json.dumps(lock))
        subprocess.run(['git', 'init', '-q'], cwd=project, check=True)
        subprocess.run(['git', 'add', '.'], cwd=project, check=True)
        subprocess.run(['git', '-c', 'user.email=user@example.invalid', '-c', 'user.name=Test',
                        'commit', '-qm', 'fixture'], cwd=project, check=True)
        tgz, integrity, sha = pack(project, self.root, REPO, VERSION)
        self.assertEqual(tgz, self.file)
        self.assertEqual(verify_archive(tgz, REPO, VERSION), integrity)
        self.assertEqual(sha, subprocess.check_output(['git', 'rev-parse', 'HEAD'], cwd=project, text=True).strip())
        for entry in ({**lock, 'version': '0.1.0'}, {**lock, 'packages': {'': {**PACKAGE, 'version': '1.0.0'}}}):
            file.write_text(json.dumps(entry))
            with self.assertRaisesRegex(ValueError, 'Lockfile'):
                pack(project, self.root, REPO, VERSION)

    def test_rejects_foreign_or_redirected_packages(self):
        for change in [dict(name='bad'), dict(private=True), dict(version='1.3.0'),
                       dict(repository={'url': 'https://github.com/other/example'}),
                       dict(publishConfig={'registry': 'https://example.test'}),
                       dict(publishConfig={'access': 'restricted'}), dict(publishConfig={'tag': 'other'})]:
            archive(self.file, {**PACKAGE, **change})
            with self.subTest(change=change), self.assertRaises(ValueError):
                verify_archive(self.file, REPO, VERSION)

    def test_rejects_unsafe_archive_members(self):
        link = tarfile.TarInfo('package/linked')
        link.type = tarfile.SYMTYPE
        for entry in [link, tarfile.TarInfo('package/package.json'), tarfile.TarInfo('package/.npmrc'),
                      tarfile.TarInfo('../escape'), tarfile.TarInfo('package/../bad')]:
            archive(self.file, extra=entry)
            with self.assertRaisesRegex(ValueError, 'Unsafe'):
                verify_archive(self.file, REPO, VERSION)

    @patch('subprocess.run')
    def test_oidc_upload_uses_the_exact_tarball_without_product_scripts(self, run):
        with patch.dict('os.environ', {'NPM_TOKEN': 'test', 'GH_TOKEN': 'test',
                                      'NODE_AUTH_TOKEN': 'test', 'ACTIONS_ID_TOKEN_REQUEST_URL': 'example'}):
            upload(self.file)
        args, kwargs = run.call_args
        self.assertEqual(args[0], ['npm', 'publish', str(self.file), '--ignore-scripts',
                                  '--access', 'public', '--registry', REGISTRY])
        self.assertIn('ACTIONS_ID_TOKEN_REQUEST_URL', kwargs['env'])
        self.assertFalse({'GH_TOKEN', 'NPM_TOKEN', 'NODE_AUTH_TOKEN'} & set(kwargs['env']))


class PublishTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.file = Path(temp.name) / 'package.tgz'
        archive(self.file)
        integrity = verify_archive(self.file, REPO, VERSION)
        self.env = dict(VERSION=VERSION, COMMIT=SHA, GITHUB_SHA=SHA, GITHUB_REF='refs/heads/main',
                        GITHUB_EVENT_NAME='push', PREVIOUS='1.2.2', RELEASE_URL=URL, INTEGRITY=integrity)
        self.server = Mock(repo=REPO)
        self.release = dict(html_url=URL, draft=False, prerelease=False, tag_name=VERSION)
        self.tip = {'object': {'sha': SHA}}
        self.server.api.side_effect = lambda path: {'git/ref/heads/main': self.tip,
                                                    'releases/tags/' + VERSION: self.release}[path]
        self.server.tag_target.return_value = SHA
        self.old = {'versions': {'1.2.2': {}}, 'dist-tags': {'latest': '1.2.2'}}
        self.new = {'versions': {VERSION: {'dist': {'integrity': integrity}}}, 'dist-tags': {'latest': VERSION}}
        self.send = Mock()
        self.fetch = Mock(return_value=self.file.read_bytes())
        self.wait = Mock()

    def run_case(self, *states):
        return publish(self.server, self.env, self.file, read=Mock(side_effect=states), send=self.send,
                       fetch=self.fetch, wait=self.wait, attempts=3)

    def test_publishes_once_then_checks_eventual_registry_and_bytes(self):
        self.assertEqual(self.run_case(self.old, OSError(), self.old, self.new), 'Published and verified')
        self.send.assert_called_once_with(self.file)
        self.fetch.assert_called_once_with(NAME, VERSION)
        self.assertEqual(self.wait.call_count, 2)
        self.assertEqual(self.run_case(self.new), 'Already published and verified')
        self.send.assert_called_once()

    def test_denies_untrusted_events_wrong_tag_wrong_commit_and_unchanged_versions(self):
        for fields in [dict(GITHUB_EVENT_NAME='pull_request'), dict(GITHUB_REF='refs/tags/main'),
                       dict(GITHUB_REF='refs/heads/feature'), dict(GITHUB_SHA='2' * 40),
                       dict(PREVIOUS=VERSION), dict(PREVIOUS='2.0.0'), dict(PREVIOUS=''),
                       dict(RELEASE_URL=''), dict(INTEGRITY='changed'), dict(VERSION='v1.2.3')]:
            with self.subTest(fields=fields), patch.dict(self.env, fields), self.assertRaises(ValueError):
                self.run_case(self.old)
        for fields in [dict(draft=True), dict(prerelease=True), dict(tag_name='1.0.0'), dict(html_url='')]:
            with patch.dict(self.release, fields), self.assertRaises(ValueError):
                self.run_case(self.old)
        with patch.dict(self.tip['object'], sha='3' * 40), self.assertRaises(ValueError):
            self.run_case(self.old)
        self.server.tag_target.return_value = '4' * 40
        with self.assertRaises(ValueError):
            self.run_case(self.old)
        self.send.assert_not_called()

    def test_manual_recovery_is_exact_and_requires_confirmation(self):
        self.env.update(GITHUB_EVENT_NAME='workflow_dispatch', GITHUB_SHA='3' * 40, PREVIOUS='')
        for value in ('', 'npm_release', 'NPM_RELEASE '):
            with patch.dict(self.env, CONFIRMATION=value), self.assertRaises(ValueError):
                self.run_case(self.old)
        self.env['CONFIRMATION'] = 'NPM_RELEASE'
        self.run_case(self.old, self.new)
        self.send.assert_called_once_with(self.file)

    def test_no_writes_on_conflicting_bytes_newer_version_or_read_error(self):
        for state in [OSError(), {'versions': {'1.3.0': {}}},
                      {'versions': {VERSION: {'dist': {'integrity': 'mismatch'}}}},
                      {**self.new, 'dist-tags': {'latest': '2.0.0'}}]:
            with self.assertRaises((OSError, RuntimeError)):
                self.run_case(state)
        self.send.assert_not_called()

    def test_corrupt_download_or_timeout_fails_without_republishing(self):
        self.fetch.return_value = b'bad'
        with self.assertRaisesRegex(RuntimeError, 'Public npm tarball'):
            self.run_case(self.old, self.new)
        self.send.assert_called_once()
        self.send.reset_mock()
        with self.assertRaisesRegex(RuntimeError, 'Could not verify'):
            self.run_case(self.old, self.old, self.old, self.old)
        self.send.assert_called_once()
