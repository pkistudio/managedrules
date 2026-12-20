"""Publish only the immutable tarball from the verified product build."""
import json
import os
from pathlib import Path
import re
import subprocess
import sys
import time
from urllib.parse import quote
from urllib.request import Request, urlopen

from .bundle import SEMVER, version_parts
from .npm_package import REGISTRY, identity, verify_archive
from .publish import GitHub


def metadata(name):
    request = Request(REGISTRY + quote(name, safe='@'), headers={'Cache-Control': 'no-cache'})
    with urlopen(request, timeout=20) as response:
        data = json.load(response)
    if data['name'] != name or not data['versions']:
        raise ValueError('Expected an existing public npm package')
    return data


def download(name, version):
    slug = name.split('/')[1]
    with urlopen(f'{REGISTRY}{name}/-/{slug}-{version}.tgz', timeout=30) as response:
        return response.read()


def upload(file):
    # Publish in the artifact directory without checking out or executing product code.
    env = os.environ.copy()
    for key in ('GH_TOKEN', 'GITHUB_TOKEN', 'NPM_TOKEN', 'NODE_AUTH_TOKEN'):
        env.pop(key, None)
    subprocess.run(['npm', 'publish', str(file), '--ignore-scripts', '--access', 'public',
                    '--registry', REGISTRY], cwd=file.parent, env=env, check=True)


def publish(github, env, file, read=metadata, send=upload, fetch=download, wait=time.sleep, attempts=20):
    repo, version = github.repo, env['VERSION']
    name = identity(repo)
    target = version_parts(version)
    commit = env['COMMIT']
    if env['GITHUB_REF'] != 'refs/heads/main' or not re.fullmatch('[0-9a-f]{40}', commit):
        raise ValueError('Publication requires main and an exact commit')
    event = env['GITHUB_EVENT_NAME']
    if event == 'push':
        if (env['GITHUB_SHA'] != commit or version_parts(env['PREVIOUS']) >= target
                or github.api('git/ref/heads/main')['object']['sha'] != commit):
            raise ValueError('Expected a version increase at the deployed main tip')
    elif event != 'workflow_dispatch' or env.get('CONFIRMATION') != 'NPM_RELEASE':
        raise ValueError('Manual recovery requires NPM_RELEASE')
    url = f'https://github.com/{repo}/releases/tag/{version}'
    release = github.api('releases/tags/' + version)
    if (env['RELEASE_URL'] != url or release['html_url'] != url or release['draft']
            or release['prerelease'] or release['tag_name'] != version
            or github.tag_target(version) != commit):
        raise ValueError('Expected the exact published GitHub Release and tag commit')
    integrity = verify_archive(file, repo, version)
    if integrity != env['INTEGRITY']:
        raise ValueError('Tarball differs from the tested build')

    def matches(info):
        entry = info['versions'].get(version)
        if entry is None:
            return False
        if entry['dist']['integrity'] != integrity:
            raise RuntimeError('The registry has different bytes for this version')
        if info['dist-tags'].get('latest') != version:
            return False
        if fetch(name, version) != file.read_bytes():
            raise RuntimeError('Public npm tarball differs from the tested build')
        return True

    info = read(name)
    if version in info['versions']:
        if not matches(info):
            raise RuntimeError('Existing version is not latest. Refusing to change dist-tags')
        return 'Already published and verified'
    if any(version_parts(v) >= target for v in info['versions'] if SEMVER.fullmatch(v)):
        raise RuntimeError('Refusing to publish an older version')
    send(file)
    for attempt in range(attempts):
        try:
            if matches(read(name)):
                return 'Published and verified'
        except OSError:
            # Registry reads can briefly fail during propagation. Never retry the write.
            pass
        if attempt + 1 < attempts:
            wait(15)
    raise RuntimeError('Could not verify the public tarball integrity and latest dist-tag')


if __name__ == '__main__':
    env = os.environ
    repo = env['GITHUB_REPOSITORY']
    status = publish(GitHub(repo), env, Path(sys.argv[1]))
    url = f"https://www.npmjs.com/package/{identity(repo)}/v/{env['VERSION']}"
    summary = f"{status} [{identity(repo)}@{env['VERSION']}]({url}) at {env['COMMIT']}."
    print(summary)
    with open(env['GITHUB_STEP_SUMMARY'], 'a', encoding='utf-8') as log:
        print(summary, file=log)
