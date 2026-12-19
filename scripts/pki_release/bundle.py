"""Build PKI Studio downloads using only the caller's explicit distribution tree."""
import hashlib
import os
from pathlib import Path
import re
import sys
from zipfile import ZIP_DEFLATED, ZipFile, ZipInfo

SUMS = 'SHA256SUMS.txt'
FILENAME = re.compile(r'[A-Za-z0-9][A-Za-z0-9._-]{0,180}')
SEMVER = re.compile(r'(0|[1-9][0-9]*)\.(0|[1-9][0-9]*)\.(0|[1-9][0-9]*)')


def version_parts(value):
    if not SEMVER.fullmatch(value):
        raise ValueError('Expected a stable X.Y.Z version')
    return tuple(map(int, value.split('.')))


def plan(event, version, previous='', requested='', prefix='v'):
    """A normal push needs a real version increase. A manual retry must name it."""
    if prefix not in ('', 'v'):
        raise ValueError('Unsupported tag prefix')
    current = version_parts(version)
    if event == 'workflow_dispatch':
        if requested and requested != version:
            raise ValueError('Requested version differs from the build')
        publish = bool(requested)
    elif event in ('push', 'pull_request'):
        if previous and current < version_parts(previous):
            raise ValueError('Version decreased')
        publish = event == 'push' and bool(previous) and version != previous
    else:
        raise ValueError('Unsupported trigger')
    return prefix + version if publish else ''


def digest(data):
    return hashlib.sha256(data).hexdigest()


def inventory(folder):
    result = {}
    if folder.is_symlink() or (folder.exists() and not folder.is_dir()):
        raise ValueError(f'Expected a directory at {folder}')
    for path in sorted(folder.rglob('*')):
        name = path.relative_to(folder)
        if path.is_symlink() or any(p.startswith('.') or '\\' in p or ':' in p
                                    or not p.isprintable() for p in name.parts):
            raise ValueError(f'Unsupported path in {folder}')
        if path.is_file():
            result[name.as_posix()] = path.read_bytes()
        elif not path.is_dir():
            raise ValueError(f'Unsupported entry in {folder}')
    return result


def manifest(files):
    return ''.join(f'{digest(data)}  {name}\n' for name, data in sorted(files.items())).encode()


def check_names(names):
    if len({key.casefold() for key in names}) != len(names):
        raise ValueError('Duplicate output names')


def seal(folder):
    """Bind the complete flat file list and the notes to the read-only build job."""
    assets = inventory(folder / 'assets')
    if not all(FILENAME.fullmatch(name) for name in assets):
        raise ValueError('Invalid release asset name')
    checksums = assets.pop(SUMS)
    if not assets or checksums != manifest(assets):
        raise ValueError('Unexpected release assets or checksums')
    return digest((folder / 'notes.md').read_bytes() + b'\0' + checksums)


def archive(file, root, members):
    check_names([*members, SUMS])
    contents = {**members, SUMS: manifest(members)}
    with ZipFile(file, 'x') as package:
        for name, data in sorted(contents.items()):
            # Use fixed metadata so identical inputs produce identical ZIPs on reruns.
            info = ZipInfo(root + '/' + name, (2000, 1, 1, 0, 0, 0))
            info.external_attr = 0o100644 << 16
            package.writestr(info, data, ZIP_DEFLATED, compresslevel=9)
    with ZipFile(file) as package:
        for name, data in contents.items():
            if package.read(root + '/' + name) != data:
                raise ValueError(f'Archive verification failed for {name}')


def build(source, output, product, standalone, expected):
    if not FILENAME.fullmatch(product) or len(product) > 140:
        raise ValueError('Invalid product filename stem')
    allowed = {'site', 'offline', 'samples', 'benchmarks', 'assets', 'notes.md'}
    if source.is_symlink() or any(p.name not in allowed or p.is_symlink() for p in source.iterdir()):
        raise ValueError('Unexpected top-level bundle input')
    site = inventory(source / 'site')
    if not site.get('index.html') or digest(site['index.html']) != expected:
        raise ValueError('Input index.html does not match the tested build')
    if standalone and len(site) != 1:
        raise ValueError('A standalone site must contain exactly one index.html')

    samples = inventory(source / 'samples')
    benchmarks = inventory(source / 'benchmarks')
    extra = inventory(source / 'assets')
    if not all(FILENAME.fullmatch(name) for name in extra):
        raise ValueError('Extra release assets must have flat, portable names')

    out = output / 'assets'
    out.mkdir(parents=True, exist_ok=False)
    if standalone:
        html = product + '.html'
        if html in extra:
            raise ValueError('Duplicate standalone HTML')
        extra[html] = site['index.html']
        site = {html: site['index.html']}
    offline = inventory(source / 'offline')
    included = {'samples/' + k: v for k, v in samples.items()}
    check_names([*site, *offline, *included])
    archive(out / (product + '-offline.zip'), product, {**site, **offline, **included})
    for suffix, files in [('samples', samples), ('benchmarks', benchmarks)]:
        if files:
            root = product + '-' + suffix
            archive(out / (root + '.zip'), root, files)

    check_names([*(p.name for p in out.iterdir()), *extra, SUMS])
    for name, data in extra.items():
        (out / name).write_bytes(data)
    (out / SUMS).write_bytes(manifest(inventory(out)))
    notes = source / 'notes.md'
    (output / 'notes.md').write_text(notes.read_text('utf-8') if notes.exists() else '',
                                     encoding='utf-8')
    return seal(output)


def main():
    env = os.environ
    tag = plan(env.get('GITHUB_EVENT_NAME', 'pull_request'), env['VERSION'],
               env.get('PREVIOUS_VERSION', ''), env.get('REQUESTED_VERSION', ''),
               env.get('TAG_PREFIX', 'v'))
    output = Path(sys.argv[2])
    fingerprint = build(Path(sys.argv[1]), output, env['PRODUCT'],
                        env.get('STANDALONE') == 'true', env['INDEX_SHA256'])
    print((output / 'assets' / SUMS).read_text(), end='')
    print('Release target:', tag or 'none')
    if env.get('GITHUB_OUTPUT'):
        with open(env['GITHUB_OUTPUT'], 'a', encoding='utf-8') as log:
            print(f'tag={tag}\nseal={fingerprint}', file=log)


if __name__ == '__main__':
    main()
