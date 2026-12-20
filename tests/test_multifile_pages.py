"""Exercise multi-file delivery, including the version transition, without publishing."""
import json
from pathlib import Path
import subprocess
import tempfile
import unittest
from urllib.parse import urlsplit
from zipfile import ZipFile

from scripts.pki_release.bundle import build, digest, plan
from scripts.pki_release.stage import stage
from scripts.pki_release.verify_site import verify


class StageAndVerify(unittest.TestCase):
    def setUp(self):
        work = tempfile.TemporaryDirectory()
        self.addCleanup(work.cleanup)
        self.root = Path(work.name)
        self.site = self.root / 'dist'
        self.dest = self.root / 'staged'
        self.dest.mkdir()
        (self.site / 'assets').mkdir(parents=True)
        self.index = b'<title>Viewer</title>'
        (self.site / 'index.html').write_bytes(self.index)
        (self.site / 'assets' / 'app #1.js').write_bytes(b'void 0')
        (self.root / 'LICENSE').write_text('MIT')
        (self.root / 'private.key').write_text('fixture outside the public folder')
        self.version('0.1.4')

    def version(self, v):
        package = {'version': v}
        (self.root / 'package.json').write_text(json.dumps(package))
        (self.root / 'package-lock.json').write_text(json.dumps({**package, 'packages': {'': package}}))

    def test_real_git_base_and_bare_tag_version_plan(self):
        def git(*args):
            return subprocess.check_output(['git', *args], cwd=self.root, text=True).strip()
        git('init', '-q')
        git('add', 'package.json')
        git('-c', 'user.name=Fixture', '-c', 'user.email=fixture@example.invalid', 'commit', '-qm', 'base')
        base = git('rev-parse', 'HEAD')
        for v, tag in [('0.1.4', ''), ('0.1.5', '0.1.5')]:
            self.version(v)
            dest = self.root / v
            dest.mkdir()
            current, previous, sha = stage(self.root, 'dist', base, dest)
            self.assertEqual((current, previous, sha), (v, '0.1.4', digest(self.index)))
            self.assertEqual(plan('push', current, previous, prefix=''), tag)
            self.assertEqual(plan('pull_request', current, previous, prefix=''), '')
            self.assertEqual(plan('workflow_dispatch', current, requested=current, prefix=''), v)

    def test_release_files_and_isolation(self):
        version, previous, sha = stage(self.root, 'dist', '0' * 40, self.dest)
        self.assertEqual(plan('push', version, previous, prefix=''), '')
        out = self.root / 'release'
        build(self.dest, out, 'Viewer', False, sha)
        with ZipFile(out / 'assets/Viewer-offline.zip') as z:
            self.assertEqual(set(z.namelist()), {'Viewer/index.html', 'Viewer/assets/app #1.js',
                'Viewer/README-offline.txt', 'Viewer/LICENSE', 'Viewer/SHA256SUMS.txt'})
            self.assertIn(b'--bind 127.0.0.1', z.read('Viewer/README-offline.txt'))
        self.assertFalse((self.dest / 'site/LICENSE').exists())

    def test_mismatches_and_unsafe_inputs_stop_staging(self):
        for folder in ('', '.', '../dist', str(self.site), 'absent'):
            with self.subTest(folder=folder), self.assertRaises(ValueError):
                stage(self.root, folder, '', self.dest)
        with self.assertRaises(ValueError):
            stage(self.root, 'dist', 'main', self.dest)
        (self.root / 'link').symlink_to(self.site)
        with self.assertRaises(ValueError):
            stage(self.root, 'link', '', self.dest)
        (self.root / 'package.json').write_text('{"version":"1.0.0"}')
        with self.assertRaisesRegex(ValueError, 'lockfile'):
            stage(self.root, 'dist', '', self.dest)

    def test_rechecks_stale_assets_and_checks_the_root(self):
        urls = []
        pauses = []

        def fetch(url):
            urls.append(url)
            if urlsplit(url).path.endswith('.js'):
                if url.endswith('attempt=1'):
                    raise subprocess.CalledProcessError(22, 'curl')
                return b'stale' if url.endswith('attempt=2') else b'void 0'
            return self.index

        n = verify(self.site, 'https://example.test/project/', 'abc', digest(self.index),
                   fetch=fetch, pause=pauses.append)
        self.assertEqual(n, 2)
        self.assertEqual(pauses, [5, 5])
        self.assertEqual(len(urls), 5)
        self.assertIn('https://example.test/project/?deployment=abc&attempt=1', urls)
        self.assertTrue(urls[-1].startswith('https://example.test/project/assets/app%20%231.js?'))

    def test_correct_index_alone_never_allows_a_release(self):
        args = (self.site, 'https://example.test/project/', 'abc')
        with self.assertRaisesRegex(RuntimeError, 'app #1.js'):
            verify(*args, digest(self.index), fetch=lambda url: self.index, attempts=1)
        with self.assertRaisesRegex(ValueError, 'validated build'):
            verify(*args, digest(b'other'), fetch=lambda url: self.fail(url))
