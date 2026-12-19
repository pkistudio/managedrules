"""Publish only the assets verified by the unprivileged package job."""
import json
import os
from pathlib import Path
import re
import subprocess
import sys
from urllib.parse import quote

from .bundle import SEMVER, digest, inventory, seal, version_parts


class GitHub:
    def __init__(self, repo):
        self.repo = repo

    def api(self, path, method='GET', **fields):
        args = ['gh', 'api', 'repos/' + self.repo + '/' + path, '--method', method]
        if fields:
            args.extend(['--input', '-'])
        return json.loads(subprocess.check_output(
            args, input=json.dumps(fields).encode() if fields else None))

    def releases(self):
        page = 1
        while True:
            batch = self.api(f'releases?per_page=100&page={page}')
            yield from batch
            if len(batch) < 100:
                return
            page += 1

    def tag_target(self, tag):
        for ref in self.api('git/matching-refs/tags/' + tag):
            if ref['ref'] == 'refs/tags/' + tag:
                obj = ref['object']
                if obj['type'] == 'tag':
                    obj = self.api('git/tags/' + obj['sha'])['object']
                return obj['sha']
        return None

    def upload(self, tag, files):
        subprocess.run(['gh', 'release', 'upload', tag, '--repo', self.repo, *files], check=True)

    def download(self, tag, name):
        # Deliberately test the public browser URL without an Authorization header.
        url = f'https://github.com/{self.repo}/releases/download/{tag}/{name}'
        return subprocess.check_output([
            'curl', '--fail', '--silent', '--show-error', '--location', '--proto', '=https',
            '--retry', '5', '--retry-all-errors', '--max-time', '120', url])


def require_tip(github, branch, sha):
    if github.api('git/ref/heads/' + quote(branch, safe='/'))['object']['sha'] != sha:
        raise RuntimeError('The default branch has advanced. Use its latest run.')


def check_assets(release, assets):
    present = set()
    for asset in release['assets']:
        name = asset['name']
        if name in present or name not in assets:
            raise RuntimeError('The release contains unexpected assets')
        data = assets[name]
        if (asset['state'] != 'uploaded' or asset['size'] != len(data)
                or asset.get('digest') != 'sha256:' + digest(data)):
            raise RuntimeError(f'Existing asset differs from this build: {name}')
        present.add(name)
    return sorted(assets.keys() - present)


def notes(github, folder, assets, tag, sha, site, marker):
    changes = github.api('releases/generate-notes', 'POST', tag_name=tag,
                         target_commitish=sha)['body']
    base = f'https://github.com/{github.repo}/releases/download/{tag}/'
    links = '\n'.join(f'- [{name}]({base}{name}) ({len(data):,} B)'
                      for name, data in sorted(assets.items()))
    product_notes = (folder / 'notes.md').read_text('utf-8').strip()
    return '\n\n'.join(section for section in [
        f'[ブラウザで開く / Open in browser]({site})', product_notes,
        '## ダウンロード / Downloads', links, changes.strip(), marker,
    ] if section)


def publish(github, folder, fingerprint, branch, sha, site, tag):
    if not re.fullmatch('[0-9a-f]{40}', sha) or not site.startswith('https://'):
        raise ValueError('Invalid commit or Pages URL')
    version = version_parts(tag.removeprefix('v'))
    if seal(folder) != fingerprint:
        raise ValueError('Bundle differs from the package job')
    assets = inventory(folder / 'assets')
    marker = f'<!-- pkistudio-release {sha} {fingerprint} -->'
    require_tip(github, branch, sha)
    releases = list(github.releases())
    matches = [r for r in releases if r['tag_name'] == tag]
    if len(matches) > 1:
        raise RuntimeError('Multiple matching releases')
    target = github.tag_target(tag)
    if target and (not matches or target != sha):
        raise RuntimeError('A conflicting tag already exists')
    if not matches or matches[0]['draft']:
        for item in releases:
            prior = item['tag_name'].removeprefix('v')
            if (not item['draft'] and not item['prerelease'] and SEMVER.fullmatch(prior)
                    and version_parts(prior) >= version):
                raise RuntimeError('The version must exceed every published stable release')

    def validate(release):
        if (release['tag_name'] != tag or release['target_commitish'] != sha
                or release['prerelease'] or release['name'] != tag
                or release['author']['login'] != 'github-actions[bot]'
                or not (release['body'] or '').rstrip().endswith(marker)):
            raise RuntimeError('Refusing to modify an unrelated release')
        return check_assets(release, assets)

    if matches:
        release = matches[0]
    else:
        body = notes(github, folder, assets, tag, sha, site, marker)
        release = github.api('releases', 'POST', tag_name=tag, target_commitish=sha,
                             name=tag, body=body, draft=True, prerelease=False)

    missing = validate(release)
    path = 'releases/' + str(release['id'])
    if release['draft']:
        if missing:
            # Never use --clobber. Only fill holes in a draft for this exact build.
            github.upload(tag, [folder / 'assets' / name for name in missing])
        release = github.api(path)
        if validate(release) or not release['draft']:
            raise RuntimeError('Draft changed or uploads are incomplete')
        require_tip(github, branch, sha)
        if github.tag_target(tag) not in (None, sha):
            raise RuntimeError('Tag changed before publication')
        release = github.api(path, 'PATCH', draft=False, make_latest='true')

    if validate(release) or release['draft'] or github.tag_target(tag) != sha:
        raise RuntimeError('Published tag or release does not match this build')
    for name, data in sorted(assets.items()):
        if github.download(tag, name) != data:
            raise RuntimeError(f'Public download mismatch: {name}')
        print('Verified', name, digest(data))
    return release['html_url']


if __name__ == '__main__':
    env = os.environ
    branch_name = env['DEFAULT_BRANCH']
    if (env['GITHUB_EVENT_NAME'] not in ('push', 'workflow_dispatch')
            or env['GITHUB_REF'] != 'refs/heads/' + branch_name):
        raise SystemExit('Publication requires the default branch')
    url = publish(GitHub(env['GITHUB_REPOSITORY']), Path(sys.argv[1]), env['BUNDLE_SEAL'],
                  branch_name, env['GITHUB_SHA'], env['PAGE_URL'], env['TAG'])
    with open(env['GITHUB_STEP_SUMMARY'], 'a', encoding='utf-8') as log:
        print(f"Published and verified [{env['TAG']}]({url}) at {env['GITHUB_SHA']}.", file=log)
    with open(env['GITHUB_OUTPUT'], 'a', encoding='utf-8') as log:
        print(f'url={url}', file=log)
