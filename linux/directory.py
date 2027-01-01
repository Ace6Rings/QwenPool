# SPDX-License-Identifier: AGPL-3.0-only
# Author/Maintainer: Ace6Rings (AI-assisted development)
"""Desktop administrator for one Tailscale coordinator."""
import threading
import time
import identity
import device_link

ROLES = {'host': 'Host', 'user': 'Caller'}


class Directory:
    """Cache only live identities briefly. Check the on-disk decision for every operation."""
    def __init__(self):
        self.own, self.peers = identity.snapshot()
        self.store = identity.Store()
        self.lock = threading.Lock()
        self.until = 0

    def online(self, fresh=False):
        with self.lock:
            if fresh or time.monotonic() >= self.until:
                self.until = 0
                current, peers = identity.snapshot()
                if not device_link.matches(self.own, current):
                    raise RuntimeError('Coordinator identity changed. Restart the coordinator.')
                self.peers = peers
                self.until = time.monotonic() + 1.5
            return self.peers

    def authorize(self, ip, role):
        if role not in ROLES:
            return None
        try:
            for peer in self.online():
                if (peer['ip'] == ip and peer['tail'] == self.own['tail']
                        and self.store.trusted(self.own, peer, 'hub-' + role)):
                    return peer['id']
        except Exception:
            return None
        return None

    def display_name(self, ip, role):
        if role not in ROLES:
            return None
        try:
            for peer in self.online():
                if (peer['ip'] == ip and peer['tail'] == self.own['tail']
                        and self.store.trusted(self.own, peer, 'hub-' + role)):
                    return peer.get('name')
        except Exception:
            return None
        return None

    def rows(self):
        online = {p['id']: p for p in self.online(True)}
        devices = dict(online)
        states = {}
        for role in ROLES:
            for peer, state in self.store.decisions(self.own, 'hub-' + role):
                key = peer['id']
                devices.setdefault(key, peer)
                if state == 'approved' and key in online and not device_link.matches(peer, online[key]):
                    state = 'changed'
                states[key, role] = state.title()
        return [(peer, key in online, *(states.get((key, role), 'New') for role in ROLES))
                for key, peer in sorted(devices.items(), key=lambda item: item[1]['name'].lower())]

    def change(self, peer, role, action):
        if role not in ROLES:
            raise ValueError('Choose a role.')
        peers = self.online(True)
        if action == 'Approve' and not any(device_link.matches(peer, p) for p in peers):
            raise RuntimeError('Device changed or went offline. Refresh before approving.')
        method = {'Approve': self.store.remember, 'Deny': self.store.deny, 'Revoke': self.store.revoke}[action]
        method(self.own, peer, 'hub-' + role)
