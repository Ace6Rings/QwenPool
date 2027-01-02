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
MANUAL_RELEASES = ('Browse releases (manual)', WEB + '/releases')
APPLET_ASSETS = ('QwenPool-Applet-windows-x86_64.exe', 'QwenPool-Applet-linux-x86_64')
SOURCE_ASSET = 'QwenPool-Source.zip'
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
        # Historical RC labels participate in manual discovery, never installation.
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


def release_assets(release):
    rows = release.get('assets')
    if not isinstance(rows, list):
        return None
    wanted = ('SHA256SUMS.txt', SOURCE_ASSET) + APPLET_ASSETS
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
    return assets


def manifest_matches(tag, commit, assets):
    manifest = get_manifest(tag)
    manifest_asset = assets['SHA256SUMS.txt']
    if len(manifest) != manifest_asset['size'] or 'sha256:' + hashlib.sha256(manifest).hexdigest() != manifest_asset['digest']:
        return False
    try:
        lines = manifest.decode('ascii').splitlines()
    except UnicodeDecodeError:
        return False
    source = [line for line in lines if line.startswith('# source-commit:')]
    if source != ['# source-commit: ' + commit]:
        return False
    for name in APPLET_ASSETS + (SOURCE_ASSET,):
        matches = [line for line in lines if line.endswith('  ' + name)]
        if matches != [assets[name]['digest'].split(':')[1] + '  ' + name]:
            return False
    return True


def installed_release_version(releases):
    """Find one corresponding published version for manual discovery only.

    A source commit match is not proof of the installed executable's bytes.
    Do not infer a version from an incomplete list, ambiguous tags or bad manifest.
    """
    if not isinstance(COMMIT, str) or not re.fullmatch(SHA, COMMIT):
        return None
    if not isinstance(releases, list) or len(releases) >= 100:
        return None
    matches = []
    seen = set()
    for release in releases:
        if not isinstance(release, dict) or type(release.get('draft')) is not bool:
            return None
        if release['draft']:
            continue
        tag = release.get('tag_name')
        if not isinstance(tag, str) or not re.fullmatch(r'[A-Za-z0-9][A-Za-z0-9._-]{0,127}', tag) or tag in seen:
            return None
        seen.add(tag)
        commit = resolved_tag_commit(tag)
        if commit is None:
            return None
        if commit == COMMIT:
            matches.append(release)
            if len(matches) > 1:
                return None
    if len(matches) != 1:
        return None
    release = matches[0]
    tag = release['tag_name']
    version = version_key(tag)
    target = release.get('target_commitish')
    if (version is None or type(release.get('prerelease')) is not bool
            or bool(version[3]) == release['prerelease']
            or not isinstance(target, str) or not target or len(target) > 256
            or (re.fullmatch(SHA, target) and target != COMMIT)):
        return None
    try:
        published = datetime.fromisoformat(release['published_at'].replace('Z','+00:00'))
        if published.tzinfo is None:
            return None
    except (KeyError, TypeError, ValueError, AttributeError, OverflowError):
        return None
    assets = release_assets(release)
    return version if assets and manifest_matches(tag, COMMIT, assets) else None


def release_link(release, include_prereleases=False, installed_version=None):
    """Reject partial, stale or source-mismatched releases before advertising.

    Prerelease acceptance is opt-in. A unique corresponding installed version
    must be known for monotonic version comparison. Manifest and source metadata
    do not establish executable provenance; the user verifies downloads manually.
    """
    if not isinstance(release, dict) or release.get('draft') is not False:
        return None
    if type(release.get('prerelease')) is not bool or (release['prerelease'] and not include_prereleases):
        return None
    tag, commit = release.get('tag_name'), release.get('target_commitish')
    version = version_key(tag)
    if (version is None or bool(version[3]) == release['prerelease']
            or installed_version is None or version <= installed_version):
        return None
    if not isinstance(commit, str) or not commit or len(commit) > 256:
        return None
    try:
        published = datetime.fromisoformat(release['published_at'].replace('Z','+00:00'))
        if published.tzinfo is None or published.timestamp() <= BUILT:
            return None
    except (KeyError, TypeError, ValueError, AttributeError, OverflowError):
        return None
    assets = release_assets(release)
    if assets is None:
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
    if not manifest_matches(tag, commit, assets):
        return None
    return ('Review newer prototype (manual)' if release['prerelease'] else 'Review newer release (manual)',
            WEB + '/releases/tag/' + urllib.parse.quote(tag, safe=''))


def check(include_prereleases=False):
    try:
        # Both channels need the installed version, possibly a prerelease.
        # A full bounded page is ambiguous: never imply it was the whole list.
        releases = get('/releases?per_page=100')
        baseline = installed_release_version(releases)
    except (OSError, ValueError, AttributeError, TypeError, KeyError):
        return MANUAL_RELEASES
    if baseline is None:
        return MANUAL_RELEASES
    ordered = [(version_key(row.get('tag_name')), row) for row in releases
               if isinstance(row, dict)]
    for _version, release in sorted((item for item in ordered if item[0] is not None),
                                    key=lambda item: item[0], reverse=True):
        try:
            link = release_link(release, include_prereleases, baseline)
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
