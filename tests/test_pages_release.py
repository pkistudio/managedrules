"""No network, credentials or live releases are required."""
import copy
import tempfile
import unittest
from pathlib import Path
from zipfile import ZipFile

from scripts.pki_release.bundle import build, digest, plan, seal
from scripts.pki_release.publish import publish

SHA = '1' * 40
SITE = 'https://pkistudio.github.io/example/'


class PlanTests(unittest.TestCase):
    def test_only_bumps_on_push_publish(self):
        self.assertEqual(plan('push', '0.10.0', '0.9.1'), 'v0.10.0')
        self.assertEqual(plan('push', '1.0.0', '0.9.1', prefix=''), '1.0.0')
        self.assertEqual(plan('push', '0.2.1', '0.2.1'), '')
        self.assertEqual(plan('push', '0.2.1', ''), '')
        self.assertEqual(plan('pull_request', '1.0.0', '0.9.1', '1.0.0'), '')

    def test_dispatch_is_opt_in_and_exact(self):
        self.assertEqual(plan('workflow_dispatch', '1.3.2', '1.3.1'), '')
        self.assertEqual(plan('workflow_dispatch', '1.3.2', requested='1.3.2'), 'v1.3.2')
        with self.assertRaises(ValueError):
            plan('workflow_dispatch', '1.3.2', requested='1.3.3')

    def test_invalid_metadata_and_triggers_fail_closed(self):
        for value in ('0.03.0', 'v1.0.0', '1.0', '1.0.0\nkey=value', '1.0.0-alpha.1', ''):
            with self.subTest(value=value), self.assertRaises(ValueError):
                plan('push', value, '0.1.0')
        with self.assertRaises(ValueError):
            plan('push', '2.0.0', '2.0.1')
        with self.assertRaises(ValueError):
            plan('pull_request_target', '2.0.0', '1.0.0')
        with self.assertRaises(ValueError):
            plan('push', '2.0.0', '1.0.0', prefix='../')


class BundleFixture(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.source = self.root / 'source'
        self.out = self.root / 'downloads'
        self.index = b'<!doctype html><title>Test</title>\n'
        self.write('site/index.html', self.index)
        self.write('samples/hello.bin', b'\x00\xab')
        self.write('assets/hello.bin', b'\x00\xab')
        self.write('notes.md', 'Release details'.encode())

    def write(self, name, contents):
        path = self.source / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(contents)

    def pack(self, standalone=True):
        return build(self.source, self.out, 'Radar', standalone, digest(self.index))


class BundleTests(BundleFixture):
    def test_standalone_archives_are_reproducible_and_self_contained(self):
        self.write('benchmarks/log.txt', b'benchmark')
        self.write('offline/guide.md', b'guide')
        first = self.pack()
        self.assertEqual(first, build(self.source, self.root / 'again', 'Radar', True, digest(self.index)))
        base = self.out / 'assets'
        self.assertEqual((base / 'Radar.html').read_bytes(), self.index)
        self.assertNotIn('notes.md', (base / 'SHA256SUMS.txt').read_text())
        for suffix, root in (('offline', 'Radar'), ('samples', 'Radar-samples'),
                             ('benchmarks', 'Radar-benchmarks')):
            with ZipFile(base / f'Radar-{suffix}.zip') as archive:
                names = archive.namelist()
                contents = archive.read(root + '/SHA256SUMS.txt').decode().splitlines()
                self.assertEqual(len(names), len(contents) + 1)
                for line in contents:
                    sha, name = line.split('  ', 1)
                    self.assertEqual(sha, digest(archive.read(root + '/' + name)))
                if suffix == 'offline':
                    self.assertEqual(archive.read('Radar/Radar.html'), self.index)
                    self.assertEqual(archive.read('Radar/samples/hello.bin'), b'\x00\xab')
                    self.assertEqual(archive.read('Radar/guide.md'), b'guide')
                    self.assertNotIn('Radar/log.txt', names)

    def test_multifile_site_is_preserved(self):
        self.write('site/static/code.js', b'const n = 1')
        with self.assertRaises(ValueError):
            self.pack()
        self.pack(standalone=False)
        self.assertFalse((self.out / 'assets/Radar.html').exists())
        with ZipFile(self.out / 'assets/Radar-offline.zip') as archive:
            self.assertEqual(archive.read('Radar/static/code.js'), b'const n = 1')
            self.assertEqual(archive.read('Radar/index.html'), self.index)

    def test_multifile_publication_preserves_bare_tags_and_titles(self):
        self.write('site/assets/app.js', b'void 0')
        fingerprint = self.pack(False)
        server = FakeGitHub()
        server.objects.append(dict(tag_name='0.1.4', draft=False, prerelease=False))
        tag = plan('push', '0.1.5', '0.1.4', prefix='')
        publish(server, self.out, fingerprint, 'main', SHA, SITE, tag)
        release = server.objects[-1]
        self.assertEqual((release['name'], release['tag_name']), ('0.1.5', '0.1.5'))
        self.assertIn('/0.1.5/Radar-offline.zip', release['body'])
        self.assertNotIn('Radar.html', server.uploaded)
        self.assertEqual(set(server.reads), set(server.uploaded))

    def test_unsafe_input_paths_and_collisions(self):
        for name in ['assets/wrong/name', 'assets/Radar.html', 'assets/sha256sums.txt',
                     'offline/samples/HELLO.bin', 'other', 'site/.env']:
            with self.subTest(name=name):
                self.write(name, b'bad')
                with self.assertRaises(ValueError):
                    self.pack(standalone=True)
                (self.source / name).unlink()
                self.out = self.root / ('next-' + name.replace('/', '_'))
        (self.source / 'site/alias').symlink_to(self.source / 'site/index.html')
        with self.assertRaises(ValueError):
            self.pack()

    def test_changed_html_or_modified_asset_is_rejected(self):
        self.write('site/index.html', b'unexpected')
        with self.assertRaises(ValueError):
            self.pack()
        self.write('site/index.html', self.index)
        self.pack()
        (self.out / 'assets/Radar.html').write_bytes(b'unexpected')
        with self.assertRaises(ValueError):
            seal(self.out)


class FakeGitHub:
    repo = 'pkistudio/example'

    def __init__(self):
        self.tip = SHA
        self.target = None
        self.objects = []
        self.calls = []
        self.uploaded = {}
        self.reads = []
        self.corrupt = False
        self.move_tip = False

    def releases(self):
        return copy.deepcopy(self.objects)

    def tag_target(self, tag):
        return self.target

    def api(self, path, method='GET', **fields):
        if path == 'git/ref/heads/main':
            return {'object': {'sha': self.tip}}
        if path == 'releases/generate-notes' and method == 'POST':
            return {'body': 'Changes since the previous release'}
        if path == 'releases' and method == 'POST':
            self.calls.append('draft')
            self.objects.append(dict(fields, id=7, assets=[], html_url='https://example.test/release',
                                     author={'login': 'github-actions[bot]'}))
        elif path == 'releases/7' and method == 'PATCH':
            self.calls.append('publish')
            self.objects[-1].update(fields)
            self.target = self.objects[-1]['target_commitish']
        elif path != 'releases/7' or method != 'GET':
            raise AssertionError((path, method))
        return copy.deepcopy(self.objects[-1])

    def upload(self, tag, paths):
        for path in paths:
            self.calls.append('upload:' + path.name)
            if path.name in self.uploaded:
                raise AssertionError('Repeated upload')
            data = path.read_bytes()
            self.uploaded[path.name] = data
            self.objects[-1]['assets'].append(dict(
                name=path.name, size=len(data), state='uploaded',
                digest='sha256:' + digest(b'bad' if self.corrupt else data)))
        if self.move_tip:
            self.tip = '2' * 40

    def download(self, tag, name):
        self.reads.append(name)
        return self.uploaded[name]


class PublishTests(BundleFixture):
    def setUp(self):
        super().setUp()
        self.fingerprint = self.pack()
        self.server = FakeGitHub()

    def release(self):
        return publish(self.server, self.out, self.fingerprint, 'main', SHA, SITE, 'v0.2.1')

    def test_draft_verify_publish_and_read_only_rerun(self):
        self.assertEqual(self.release(), 'https://example.test/release')
        server = self.server
        self.assertEqual(server.calls[0], 'draft')
        self.assertEqual(server.calls[-1], 'publish')
        self.assertEqual(set(server.reads), set(server.uploaded))
        self.assertEqual(server.target, SHA)
        self.assertIn('Release details', server.objects[0]['body'])
        self.assertIn('Changes since the previous release', server.objects[0]['body'])
        self.assertIn('/v0.2.1/Radar.html', server.objects[0]['body'])
        server.calls.clear()
        self.release()
        self.assertFalse(server.calls)

    def test_recover_missing_files_only(self):
        self.server.move_tip = True
        with self.assertRaisesRegex(RuntimeError, 'advanced'):
            self.release()
        self.assertTrue(self.server.objects[0]['draft'])
        self.server.tip, self.server.move_tip = SHA, False
        asset = self.server.objects[0]['assets'].pop()
        del self.server.uploaded[asset['name']]
        self.server.calls.clear()
        self.release()
        self.assertEqual(self.server.calls, ['upload:' + asset['name'], 'publish'])

    def test_corrupt_upload_cannot_be_published_or_overwritten(self):
        self.server.corrupt = True
        for attempt in range(2):
            with self.assertRaisesRegex(RuntimeError, 'differs'):
                self.release()
        self.assertNotIn('publish', self.server.calls)
        self.assertTrue(self.server.objects[0]['draft'])

    def test_refuse_unrelated_draft(self):
        self.server.objects = [dict(tag_name='v0.2.1', target_commitish='manual', draft=True)]
        with self.assertRaisesRegex(RuntimeError, 'unrelated'):
            self.release()
        self.assertFalse(self.server.calls)

    def test_no_overwriting_tags_or_downgrading(self):
        self.server.target = SHA
        with self.assertRaisesRegex(RuntimeError, 'tag'):
            self.release()
        self.server.target = None
        self.server.objects = [dict(tag_name='0.10.0', draft=False, prerelease=False)]
        with self.assertRaisesRegex(RuntimeError, 'stable release'):
            self.release()
        self.assertFalse(self.server.calls)

    def test_untrusted_notes_and_stale_commits_cannot_create_drafts(self):
        self.server.tip = '2' * 40
        with self.assertRaisesRegex(RuntimeError, 'advanced'):
            self.release()
        (self.out / 'notes.md').write_text('other notes')
        with self.assertRaisesRegex(ValueError, 'package job'):
            self.release()
        self.assertFalse(self.server.calls)

    def test_bad_public_download_is_detected_without_republishing(self):
        self.release()
        self.server.uploaded['Radar.html'] = b'incorrect'
        self.server.calls.clear()
        with self.assertRaisesRegex(RuntimeError, 'download mismatch'):
            self.release()
        self.assertFalse(self.server.calls)
