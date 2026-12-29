#!/usr/bin/env python3
"""Digest check of a mirrored add-on image against upstream (WOOW pipeline component-updates/396, Q604).

  python ci/mirror_digest.py <addon dir> [--arch amd64 --arch aarch64]

Reads the add-on's config.yaml (image, version) and .mirror/image-map.json (upstream_image) and checks that, for
each shipped architecture, the WOOW mirror at <image>:<version> serves the very same image manifest (same digest)
as upstream at <upstream_image>:<version>. An `{arch}` image is compared per architecture tag.

The index digests usually differ (skopeo copy --all rewrites the index, e.g. with zstd annotations), so the
per-architecture manifest digest is what must match; both index digests are printed for the record. Needs
`docker buildx imagetools` (registry reads only, no pull). Exit 1 when a digest differs or an image is missing.
"""
import argparse, hashlib, json, pathlib, subprocess, sys
import yaml

PLATFORM = {'amd64': ('amd64', None), 'aarch64': ('arm64', None), 'armv7': ('arm', 'v7'), 'armhf': ('arm', 'v6'), 'i386': ('386', None)}


def raw(ref):
    r = subprocess.run(['docker', 'buildx', 'imagetools', 'inspect', '--raw', ref], capture_output=True)
    if r.returncode:
        raise LookupError(f'{ref}: {r.stderr.decode(errors="replace").strip()}')
    return r.stdout


def digests(ref, arches):
    """(top-level digest, {arch: manifest digest}) of `ref`."""
    body = raw(ref)
    top = 'sha256:' + hashlib.sha256(body).hexdigest()
    doc = json.loads(body)
    if 'manifests' not in doc:  # a single-platform manifest: it is the image of every requested arch
        return top, {a: top for a in arches}
    found = {}
    for m in doc['manifests']:
        p = m.get('platform') or {}
        for a in arches:
            want_arch, want_variant = PLATFORM[a]
            if p.get('os') == 'linux' and p.get('architecture') == want_arch and (want_variant is None or p.get('variant') == want_variant):
                found.setdefault(a, m['digest'])
    return top, found


def main(argv=None):
    p = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    p.add_argument('addon_dir', type=pathlib.Path)
    p.add_argument('--arch', action='append', help='shipped architecture (default: amd64 and aarch64, those config.yaml lists)')
    p.add_argument('--map', type=pathlib.Path, default=pathlib.Path('.mirror/image-map.json'))
    a = p.parse_args(argv)
    config = yaml.safe_load((a.addon_dir / 'config.yaml').read_text(encoding='utf-8'))
    entry = next((e for e in json.loads(a.map.read_text(encoding='utf-8'))['addons'] if e['dir'] == a.addon_dir.name), None)
    if entry is None:
        print(f'::error title=Mirror digest::{a.map} has no entry for {a.addon_dir.name}'); return 1
    version = str(config['version'])
    arches = a.arch or [x for x in ('amd64', 'aarch64') if x in (config.get('arch') or [])]
    mirror, upstream = config.get('image'), entry.get('upstream_image')
    if not mirror or not upstream:
        print(f'::error title=Mirror digest::{a.addon_dir.name} needs config.yaml image and image-map upstream_image'); return 1
    if entry.get('version') and str(entry['version']) != version:
        print(f'::error title=Mirror digest::image-map.json says {entry["version"]}, config.yaml says {version}'); return 1
    problems = []
    groups = [[x] for x in arches] if '{arch}' in mirror else [arches]
    for group in groups:
        sub = lambda img: img.replace('{arch}', group[0])
        m_ref, u_ref = f'{sub(mirror)}:{version}', f'{sub(upstream)}:{version}'
        try:
            m_top, m = digests(m_ref, group)
            u_top, u = digests(u_ref, group)
        except LookupError as e:
            problems.append(str(e)); continue
        print(f'mirror   {m_ref}  {m_top}')
        print(f'upstream {u_ref}  {u_top}')
        for arch in group:
            if arch not in m or arch not in u:
                problems.append(f'{arch}: missing in {"mirror" if arch not in m else "upstream"} ({m_ref if arch not in m else u_ref})')
            elif m[arch] != u[arch]:
                problems.append(f'{arch}: mirror {m[arch]} is not upstream {u[arch]}')
            else:
                print(f'  {arch}: {m[arch]} (same)')
    for prob in problems:
        print(f'::error title=Mirror digest::{prob}')
    print(f'digest check {a.addon_dir.name} {version}: {"passed" if not problems else "FAILED"} ({len(arches)} arch(es), {len(problems)} problem(s))')
    return 1 if problems else 0


if __name__ == '__main__':
    raise SystemExit(main())
