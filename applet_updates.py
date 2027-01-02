# SPDX-License-Identifier: AGPL-3.0-only
# Author/Maintainer: Ace6Rings (AI-assisted development)
"""Open GitHub downloads without executing remote code."""
from datetime import datetime
import json
import re
import urllib.error
import urllib.request

try:
    from applet_version import COMMIT, BUILT
except ImportError:
    COMMIT, BUILT = '', 0

WEB = 'https://github.com/Ace6Rings/QwenPool'
API = 'https://api.github.com/repos/Ace6Rings/QwenPool'
BUILDS = WEB + '/actions/workflows/build-applet.yml?query=branch%3Aquick-sessions'


def get(path):
    req = urllib.request.Request(API + path, headers={'User-Agent':'QwenPool-Applet'})
    with urllib.request.urlopen(req, timeout=7) as response:
        return json.loads(response.read(1048576))


def check():
    try:
        release = get('/releases/latest')
    except urllib.error.HTTPError as exc:
        if exc.code != 404:
            raise
    else:
        published = datetime.fromisoformat(release['published_at'].replace('Z','+00:00'))
        if published.timestamp() > BUILT and release.get('assets'):
            return 'New release', WEB + '/releases/latest'
    head = get('/commits/quick-sessions')['sha']
    if head == COMMIT:
        return None
    if not re.fullmatch('[0-9a-f]{40}', head):
        raise ValueError('Invalid commit')
    if COMMIT and get('/compare/' + COMMIT + '...' + head)['status'] == 'behind':
        return None
    runs = get('/actions/workflows/build-applet.yml/runs?head_sha=' + head)['workflow_runs']
    for run in runs:
        if run['head_sha'] == head and run.get('conclusion') == 'success':
            return 'Get latest build', WEB + '/actions/runs/' + str(int(run['id']))
    return 'New commit - view builds', BUILDS
