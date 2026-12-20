"""Prepare and validate a versioned npm tarball without running lifecycle hooks."""
import base64
import hashlib
import json
import os
from pathlib import Path, PurePosixPath
import re
import subprocess
import tarfile
import tempfile

from .bundle import version_parts

REGISTRY = 'https://registry.npmjs.org/'


def identity(repo):
    if not re.fullmatch(r'pkistudio/[a-z0-9][a-z0-9-]*', repo):
        raise ValueError('Expected a PKI Studio product repository')
    return '@' + repo


def verify_manifest(manifest, repo, version):
    version_parts(version)
    if (manifest.get('name') != identity(repo) or manifest.get('version') != version
            or manifest.get('private')):
        raise ValueError('Unexpected package name, version or visibility')
    source = manifest.get('repository', {}).get('url', '')
    if source.removeprefix('git+').removesuffix('.git') != 'https://github.com/' + repo:
        raise ValueError('Package repository does not match the calling project')
    config = manifest.get('publishConfig', {})
    if (set(config) - {'access', 'registry'} or config.get('access', 'public') != 'public'
            or config.get('registry', REGISTRY).rstrip('/') != REGISTRY.rstrip('/')):
        raise ValueError('Unexpected npm publishConfig')


def verify_archive(file, repo, version):
    if not file.is_file() or file.is_symlink():
        raise ValueError('Missing npm package')
    names = set()
    with tarfile.open(file, mode='r:gz') as archive:
        for entry in archive:
            path = PurePosixPath(entry.name)
            if (not entry.isfile() or path.as_posix() != entry.name or not path.parts
                    or path.parts[0] != 'package' or '..' in path.parts
                    or '\\' in entry.name or entry.name in names or path.name == '.npmrc'):
                raise ValueError('Unsafe or duplicate package member')
            names.add(entry.name)
        if 'package/package.json' not in names:
            raise ValueError('Missing npm manifest')
        verify_manifest(json.load(archive.extractfile('package/package.json')), repo, version)
    return 'sha512-' + base64.b64encode(hashlib.sha512(file.read_bytes()).digest()).decode()


def pack(root, directory, repo, version):
    verify_manifest(json.loads((root / 'package.json').read_bytes()), repo, version)
    lock = json.loads((root / 'package-lock.json').read_bytes())
    for data in [lock, lock['packages']['']]:
        if data['name'] != identity(repo) or data['version'] != version:
            raise ValueError('Lockfile does not match the npm package')
    commit = subprocess.check_output(['git', 'rev-parse', 'HEAD'], cwd=root, text=True).strip()
    if not re.fullmatch(r'[0-9a-f]{40}', commit):
        raise ValueError('Invalid checked-out revision')
    metadata, = json.loads(subprocess.check_output([
        'npm', 'pack', '--ignore-scripts', '--json', '--pack-destination', str(directory)
    ], cwd=root))
    expected = f"{repo.replace('/', '-')}-{version}.tgz"
    if metadata['filename'] != expected:
        raise ValueError('Unexpected tarball filename')
    target = directory / 'package.tgz'
    (directory / expected).rename(target)
    integrity = verify_archive(target, repo, version)
    if metadata['integrity'] != integrity:
        raise ValueError('npm pack returned a different integrity')
    return target, integrity, commit


if __name__ == '__main__':
    env = os.environ
    workspace = Path(env['GITHUB_WORKSPACE'])
    folder = Path(tempfile.mkdtemp(prefix='tested-npm-', dir=env['RUNNER_TEMP']))
    package, integrity, commit = pack(workspace, folder, env['GITHUB_REPOSITORY'], env['VERSION'])
    with open(env['GITHUB_OUTPUT'], 'a', encoding='utf-8') as log:
        print(f'path={package}\nintegrity={integrity}\ncommit={commit}', file=log)
    print(f"Prepared {identity(env['GITHUB_REPOSITORY'])}@{env['VERSION']} at {commit} {integrity}")
