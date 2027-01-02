# SPDX-License-Identifier: AGPL-3.0-only
# Author/Maintainer: Ace6Rings (AI-assisted development)
"""Offer verified release links; never install or execute downloaded code."""
from datetime import datetime
import hashlib
import json
import re
import urllib.error
import urllib.parse
import urllib.request

try:
    from applet_version import COMMIT, BUILT
except ImportError:
    COMMIT, BUILT = '', 0

WEB = 'https://github.com/Ace6Rings/QwenPool'
API = 'https://api.github.com/repos/Ace6Rings/QwenPool'
BUILDS = WEB + '/actions/workflows/build-applet.yml?query=branch%3Aquick-sessions'
APPLET_ASSETS = ('QwenPool-Applet-windows-x86_64.exe', 'QwenPool-Applet-linux-x86_64')
SHA = r'[0-9a-f]{40}'
DIGEST = r'sha256:[0-9a-f]{64}'


def get(path):
    req = urllib.request.Request(API + path, headers={'User-Agent':'QwenPool-Applet'})
    with urllib.request.urlopen(req, timeout=7) as response:
        return json.loads(response.read(1048576))


def get_manifest(tag):
    # Use only a URL constructed from the known repository and validated tag.
    url = WEB + '/releases/download/' + urllib.parse.quote(tag, safe='') + '/SHA256SUMS.txt'
    req = urllib.request.Request(url, headers={'User-Agent':'QwenPool-Applet'})
    with urllib.request.urlopen(req, timeout=7) as response:
        return response.read(65537)


def version_key(tag):
    """Order conventional releases and known historical RC labels numerically."""
    if not isinstance(tag, str):
        return None
    number = r'(0|[1-9][0-9]{0,8})'
    version = 'v' + number + r'\.' + number + r'\.' + number
    stable = re.fullmatch(version, tag)
    if stable:
        return (*map(int, stable.groups()), 1, 0)
    rc = re.fullmatch(version + r'-rc\.' + number, tag)
    if rc is None:
        # Historical published prototypes remain manually discoverable only.
        rc = re.fullmatch(version + '-rc' + number + r'\.prototype(?:\.final)?', tag)
    if rc:
        major, minor, patch, candidate = map(int, rc.groups())
        return major, minor, patch, 0, candidate
    return None


def resolved_tag_commit(tag):
    """Resolve exact GitHub tag refs, never a similarly named branch."""
    ref = 'refs/tags/' + tag
    row = get('/git/ref/tags/' + urllib.parse.quote(tag, safe=''))
    if not isinstance(row, dict) or row.get('ref') != ref:
        return None
    obj = row.get('object')
    seen = set()
    for _ in range(5):
        if not isinstance(obj, dict):
            return None
        sha = obj.get('sha')
        if not isinstance(sha, str) or not re.fullmatch(SHA, sha) or sha in seen:
            return None
        seen.add(sha)
        if obj.get('type') == 'commit':
            return sha
        if obj.get('type') != 'tag':
            return None
        row = get('/git/tags/' + sha)
        if not isinstance(row, dict) or row.get('sha') != sha:
            return None
        obj = row.get('object')
    return None


def release_link(release, include_prereleases=False):
    """Reject partial, stale or source-mismatched releases before advertising.

    Prerelease acceptance is opt-in. Manifest hashes are checked against GitHub's
    asset digests, not a signature; the user downloads and verifies separately.
    """
    if not isinstance(release, dict) or release.get('draft') is not False:
        return None
    if type(release.get('prerelease')) is not bool or (release['prerelease'] and not include_prereleases):
        return None
    tag, commit = release.get('tag_name'), release.get('target_commitish')
    version = version_key(tag)
    if version is None or bool(version[3]) == release['prerelease']:
        return None
    if not isinstance(commit, str) or not commit or len(commit) > 256:
        return None
    try:
        published = datetime.fromisoformat(release['published_at'].replace('Z','+00:00'))
        if published.tzinfo is None or published.timestamp() <= BUILT:
            return None
    except (KeyError, TypeError, ValueError, AttributeError, OverflowError):
        return None
    rows = release.get('assets')
    if not isinstance(rows, list):
        return None
    wanted = ('SHA256SUMS.txt',) + APPLET_ASSETS
    assets = {}
    for name in wanted:
        found = [row for row in rows if isinstance(row, dict) and row.get('name') == name]
        if len(found) != 1:
            return None
        row = found[0]
        if (row.get('state') != 'uploaded' or type(row.get('size')) is not int or row['size'] <= 0
                or not isinstance(row.get('digest'), str) or not re.fullmatch(DIGEST, row['digest'])):
            return None
        assets[name] = row
    if assets['SHA256SUMS.txt']['size'] > 65536:
        return None
    # The exact tag must resolve to the declared commit, and installed builds
    # must not be offered older or unrelated source history.
    tag_commit = resolved_tag_commit(tag)
    if not tag_commit or tag_commit == COMMIT or (re.fullmatch(SHA, commit) and tag_commit != commit):
        return None
    # GitHub may report the original branch label even for a pre-existing tag.
    # The exact tag, manifest and installed ancestry determine source identity.
    commit = tag_commit
    if COMMIT and (not re.fullmatch(SHA, COMMIT) or get('/compare/' + COMMIT + '...' + commit).get('status') != 'ahead'):
        return None
    manifest = get_manifest(tag)
    manifest_asset = assets['SHA256SUMS.txt']
    if len(manifest) != manifest_asset['size'] or 'sha256:' + hashlib.sha256(manifest).hexdigest() != manifest_asset['digest']:
        return None
    try:
        lines = manifest.decode('ascii').splitlines()
    except UnicodeDecodeError:
        return None
    source = [line for line in lines if line.startswith('# source-commit:')]
    if source != ['# source-commit: ' + commit]:
        return None
    for name in APPLET_ASSETS:
        matches = [line for line in lines if line.endswith('  ' + name)]
        if matches != [assets[name]['digest'].split(':')[1] + '  ' + name]:
            return None
    return ('New verified prototype' if release['prerelease'] else 'New verified release',
            WEB + '/releases/tag/' + urllib.parse.quote(tag, safe=''))


def check(include_prereleases=False):
    try:
        releases = get('/releases?per_page=20') if include_prereleases else [get('/releases/latest')]
    except urllib.error.HTTPError as exc:
        if exc.code != 404:
            raise
    else:
        ordered = [(version_key(row.get('tag_name')), row) for row in releases
                   if isinstance(row, dict)] if isinstance(releases, list) else []
        for _version, release in sorted((item for item in ordered if item[0] is not None),
                                        key=lambda item: item[0], reverse=True):
            try:
                link = release_link(release, include_prereleases)
            except (OSError, ValueError, AttributeError, TypeError):
                # A broken asset or metadata query never becomes a trusted link.
                continue
            if link:
                return link
    # If no complete corresponding release exists, show the CI build page,
    # not an unverified asset or a remote installer.
    head = get('/commits/quick-sessions')['sha']
    if head == COMMIT:
        return None
    if not re.fullmatch(SHA, head):
        raise ValueError('Invalid commit')
    if COMMIT and (not re.fullmatch(SHA, COMMIT) or get('/compare/' + COMMIT + '...' + head)['status'] != 'ahead'):
        return None
    runs = get('/actions/workflows/build-applet.yml/runs?head_sha=' + head)['workflow_runs']
    for run in runs:
        if run['head_sha'] == head and run.get('conclusion') == 'success':
            regressions = get('/actions/workflows/ci.yml/runs?head_sha=' + head)['workflow_runs']
            # The current commit needs a completed, successful full regression,
            # not merely a successful executable packaging run.
            latest = next((r for r in regressions if r.get('head_sha') == head), None)
            if latest and latest.get('conclusion') == 'success':
                return 'View tested CI build', WEB + '/actions/runs/' + str(int(run['id']))
            return 'Build tests pending or failed', BUILDS
    return 'New commit - view builds', BUILDS
