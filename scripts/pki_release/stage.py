"""Stage only a tested public directory and offline instructions for a Node project."""
import json
import os
from pathlib import Path
import re
import subprocess
import tempfile

from .bundle import digest, inventory, version_parts


def version_of(data):
    version = json.loads(data)['version']
    version_parts(version)
    return version


def previous_version(root, sha):
    if not sha or sha == '0' * 40:
        return ''
    if not re.fullmatch('[0-9a-f]{40}', sha):
        raise ValueError('Expected a full base commit SHA')
    return version_of(subprocess.check_output(['git', 'show', sha + ':package.json'], cwd=root))


def stage(root, site, base, destination):
    version = version_of((root / 'package.json').read_bytes())
    lock = json.loads((root / 'package-lock.json').read_bytes())
    if version != lock['version'] or version != lock['packages']['']['version']:
        raise ValueError('The lockfile and package versions must agree')
    previous = previous_version(root, base)

    folder = Path(site)
    if folder.is_absolute() or not folder.parts or any(x.startswith('.') for x in folder.parts):
        raise ValueError('Select a public subdirectory')
    source = root / folder
    if source.resolve() != root.resolve() / folder:
        raise ValueError('The public directory cannot traverse symlinks')
    public = inventory(source)
    if not public.get('index.html'):
        raise ValueError('Missing or empty public index.html')
    target = destination / 'site'
    target.mkdir()
    for name, data in public.items():
        file = target / name
        file.parent.mkdir(parents=True, exist_ok=True)
        file.write_bytes(data)

    offline = destination / 'offline'
    offline.mkdir()
    license_file = root / 'LICENSE'
    if license_file.is_file() and not license_file.is_symlink():
        (offline / 'LICENSE').write_bytes(license_file.read_bytes())
    message = (
        'Extract the ZIP into a new directory. From the folder containing index.html, '
        'start a loopback-only static server. For example, with Python 3 run\n\n'
        '    python3 -m http.server 8000 --bind 127.0.0.1\n\n'
        'Open http://127.0.0.1:8000/ in a browser. Stop the server with Ctrl+C when finished.\n'
    )
    (offline / 'README-offline.txt').write_text(message, encoding='utf-8')
    (destination / 'notes.md').write_text(
        'The ZIP contains the verified Pages files and a SHA-256 manifest. '
        'See `README-offline.txt` for local use.\n', encoding='utf-8')
    return version, previous, digest(public['index.html'])


if __name__ == '__main__':
    directory = Path(tempfile.mkdtemp(prefix='pages-input-', dir=os.environ['RUNNER_TEMP']))
    current, previous, sha = stage(Path(os.environ['GITHUB_WORKSPACE']), os.environ['WEBSITE'],
                                   os.environ['BASE_SHA'], directory)
    with open(os.environ['GITHUB_OUTPUT'], 'a', encoding='utf-8') as output:
        print(f'directory={directory}\nversion={current}\nprevious={previous}\nsha={sha}', file=output)
    print(f'Version {current}, previous {previous or "none"}, index.html {sha}')
