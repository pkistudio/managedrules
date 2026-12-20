"""Compare each deployed URL with the immutable build before authorizing publication."""
import os
from pathlib import Path
import subprocess
import sys
import time
from urllib.parse import quote, urlsplit

from .bundle import digest, inventory


def download(url):
    return subprocess.check_output([
        'curl', '--fail', '--silent', '--show-error', '--location', '--proto', '=https',
        '--max-time', '20', url])


def verify(folder, site, commit, expected, fetch=download, pause=time.sleep, attempts=20):
    url = urlsplit(site)
    if url.scheme != 'https' or not url.hostname or url.query or url.fragment:
        raise ValueError('Expected an HTTPS Pages URL')
    source = inventory(folder)
    if not source.get('index.html') or digest(source['index.html']) != expected:
        raise ValueError('Site artifact differs from the validated build')
    # The default URL and explicit index can have different cache entries.
    pending = {'': source['index.html'], **source}
    for attempt in range(1, attempts + 1):
        for path in list(pending):
            address = (site.rstrip('/') + '/' + quote(path, safe='/')
                       + '?deployment=' + quote(commit, safe='') + f'&attempt={attempt}')
            try:
                body = fetch(address)
            except subprocess.CalledProcessError:
                continue
            if body == pending[path]:
                print('Verified', path or '/', digest(body))
                del pending[path]
        if not pending:
            return len(source)
        if attempt < attempts:
            pause(5)
    raise RuntimeError('Published files did not match: ' + ', '.join(p or '/' for p in pending))


if __name__ == '__main__':
    site = os.environ['SITE']
    count = verify(Path(sys.argv[1]), site, os.environ['GITHUB_SHA'], os.environ['EXPECTED'])
    with open(os.environ['GITHUB_STEP_SUMMARY'], 'a', encoding='utf-8') as log:
        print(f'Verified {site} and all {count} public files.', file=log)
        if not os.environ.get('TAG'):
            print('Pages only. No release requested.', file=log)
