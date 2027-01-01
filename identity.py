# SPDX-License-Identifier: AGPL-3.0-only
# Author/Maintainer: Ace6Rings (AI-assisted development)
"""Saved local permissions. Only Tailscale's live view is an identity authority."""
from datetime import datetime, timezone
import hashlib
import ipaddress
import re
import secrets
from pathlib import Path

import pool
import quicknet


def _role(role):
    if role not in ('host', 'user', 'hub-host', 'hub-user', 'direct-host', 'direct-user'):
        raise ValueError('Choose host or user.')
    return role


def _device(d):
    """Whitelist public fields only. Never persist a whole Tailscale response."""
    if (not isinstance(d, dict)
            or any(not isinstance(d.get(k), str) for k in ('id', 'tail', 'ip', 'name', 'user'))
            or not re.fullmatch(r'[A-Za-z0-9_-]{1,128}', d['id'])
            or not re.fullmatch(r'[A-Za-z0-9_.-]{1,255}', d['tail'])
            or not re.fullmatch(r'[0-9]{1,24}', d['user'])
            or ipaddress.IPv4Address(d['ip']) not in quicknet.TAIL
            or not re.fullmatch(r'[A-Za-z0-9_.? -]{1,100}', d['name'])):
        raise ValueError('Invalid device identity.')
    return {k: d[k] for k in ('id', 'tail', 'ip', 'user', 'name')}


def _online(node, tail, *, allow_offline=False):
    if (node.get('Expired') or node.get('InNetworkMap') is False
            or (node.get('Online') is not True and not
                (allow_offline and node.get('Online') is False and node.get('InNetworkMap') is True))):
        return None
    expiry = node.get('KeyExpiry')
    if expiry and datetime.fromisoformat(expiry.replace('Z', '+00:00')) <= datetime.now(timezone.utc):
        return None
    name = node.get('HostName') or node.get('DNSName') or 'Unnamed device'
    user = node.get('UserID')
    return _device(dict(id=node.get('ID'), tail=tail, ip=quicknet._address(node),
                        user=str(user), name=re.sub(r'[^A-Za-z0-9_. -]', '?', name)[:100]))


def _is_owner(node):
    """True only when Tailscale's live control-plane status grants is-owner to this untagged node."""
    if not isinstance(node, dict) or node.get('Tags'):
        return False
    cap_map = node.get('CapMap')
    if isinstance(cap_map, dict) and 'https://tailscale.com/cap/is-owner' in cap_map:
        return True
    caps = node.get('Capabilities')
    if isinstance(caps, list) and 'https://tailscale.com/cap/is-owner' in caps:
        return True
    return False


def require_owner(own):
    if not isinstance(own, dict) or own.get('is_owner') is not True:
        raise RuntimeError('Only the owner of this Tailscale network can run the Coordinator.')


def snapshot(*,include_offline=False):
    return snapshot_from_state(quicknet._status(),include_offline=include_offline)

def snapshot_from_state(state,*,include_offline=False):
    """Parse a locally verified daemon status object without a second CLI lookup."""
    try:
        net = state['CurrentTailnet']
        tail = net.get('StableID') or net['MagicDNSSuffix']
        self_node = state['Self']
        own = _online(self_node, tail)
        if not own:
            raise RuntimeError('This PC is offline or its device key expired. Reconnect Tailscale.')
        own['is_owner'] = _is_owner(self_node)
        owner_login = None
        users = state.get('User')
        if isinstance(users, dict):
            me = users.get(str(self_node.get('UserID')))
            if isinstance(me, dict) and isinstance(me.get('LoginName'), str):
                owner_login = me['LoginName'][:100]
        if owner_login:
            own['login'] = owner_login
        peers, ids, ips = [], {own['id']}, {own['ip']}
        for node in (state.get('Peer') or {}).values():
            peer = _online(node, tail,allow_offline=include_offline)
            if not peer:
                continue
            if peer['id'] in ids or peer['ip'] in ips:
                raise RuntimeError('Ambiguous Tailscale device identity. Refresh and try again.')
            ids.add(peer['id'])
            ips.add(peer['ip'])
            if include_offline:peer['online']=node.get('Online') is True
            peers.append(peer)
        return own, sorted(peers, key=lambda d: (d['name'].lower(), d['ip']))
    except (AttributeError, KeyError, TypeError, ValueError):
        raise RuntimeError('Could not verify device identity. Check Tailscale and refresh.') from None


def _binding(d):
    return tuple(d[k] for k in ('tail', 'id', 'user', 'ip'))


class Store:
    """One private file per pair and local role so unrelated writes cannot undo revocation."""
    def __init__(self, root=None):
        self.root = pool.private_dir(Path(root) if root is not None else
                                     pool.default_state('worker').parent.parent / 'QwenPoolDevices')

    def _prefix(self, own, role):
        key = pool.as_json(['coordinator-v1', _role(role), _binding(_device(own))])
        return hashlib.sha256(key).hexdigest() + '-'

    def _file(self, own, peer, role):
        key = _device(peer)['id'].encode('ascii')
        return self.root / (self._prefix(own, role) + hashlib.sha256(key).hexdigest() + '.json')

    def remember(self, own, peer, role):
        self._save(own, peer, role, 'approved')

    def deny(self, own, peer, role):
        self._save(own, peer, role, 'denied')

    def revoke(self, own, peer, role):
        self._save(own, peer, role, 'revoked')

    def _save(self, own, peer, role, decision):
        path = self._file(own, peer, role)
        if own['tail'] != peer['tail'] or own['ip'] == peer['ip'] or own['id'] == peer['id']:
            raise ValueError('Choose another device on this tailnet.')
        pool.atomic_json(path, dict(own=_device(own), peer=_device(peer), role=role, decision=decision, epoch=secrets.token_hex(16)))

    def _read(self, path, own, role):
        try:
            saved = pool.from_json(pool.read_private(path))
        except FileNotFoundError:
            return None
        try:
            peer = _device(saved['peer'])
            if (saved['role'] == role and saved['decision'] in ('approved', 'denied', 'revoked')
                    and _binding(_device(saved['own'])) == _binding(own)
                    and self._file(own, peer, role) == path and peer['tail'] == own['tail']
                    and own['id'] != peer['id'] and own['ip'] != peer['ip']):
                epoch=saved.get('epoch')
                if epoch is not None and (not isinstance(epoch,str) or not re.fullmatch(r'[0-9a-f]{32}',epoch)):
                    raise ValueError('Invalid grant epoch')
                return peer, saved['decision'], epoch
        except (TypeError, ValueError, KeyError):
            pass
        raise RuntimeError('Saved pairing is invalid. Remove it before reconnecting.')

    def trusted(self, own, peer, role):
        try:
            saved = self._read(self._file(own, peer, role), own, role)
            return saved is not None and saved[1] == 'approved' and _binding(saved[0]) == _binding(peer)
        except (ValueError, RuntimeError, pool.PoolError, OSError):
            return False

    def approval_epoch(self,own,peer,role):
        """A fresh nonce per approval. Legacy decisions cannot issue new grants."""
        try:
            saved=self._read(self._file(own,peer,role),own,role)
            if saved is not None and saved[1]=='approved' and _binding(saved[0])==_binding(peer):
                return saved[2]
        except (ValueError,RuntimeError,pool.PoolError,OSError):
            pass
        return None

    def denied(self, own, peer, role):
        # Keep blocking the same device ID even if it changes address.
        try:
            saved = self._read(self._file(own, peer, role), own, role)
            return saved is not None and saved[1] in ('denied', 'revoked')
        except (ValueError, RuntimeError, pool.PoolError, OSError):
            return True

    def entries(self, own, role):
        return [peer for peer, decision in self.decisions(own, role)]

    def decisions(self, own, role):
        pool.private_dir(self.root, create=False)
        files = self.root.glob(self._prefix(own, role) + '*.json')
        peers = (self._read(path, own, role) for path in files)
        return sorted(((p[0],p[1]) for p in peers if p), key=lambda p: (p[0]['name'].lower(), p[0]['ip']))

    def forget(self, own, peer, role):
        path = self._file(own, peer, role)
        pool.private_dir(self.root, create=False)
        try:
            pool.verify_private(path, 'file')
            path.unlink()
        except FileNotFoundError:
            pass
