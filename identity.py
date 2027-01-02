# SPDX-License-Identifier: AGPL-3.0-only
# Author/Maintainer: Ace6Rings (AI-assisted development)
"""Saved local permissions. Only Tailscale's live view is an identity authority."""
from datetime import datetime, timezone
import hashlib
import ipaddress
import re
from pathlib import Path

import pool
import quicknet


def _role(role):
    if role not in ('host', 'user', 'hub-host', 'hub-user'):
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


def _online(node, tail):
    if node.get('Online') is not True or node.get('Expired') or node.get('InNetworkMap') is False:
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


def _dns_labels(value, *, trailing_dot):
    if not isinstance(value, str):
        raise ValueError('Unknown Tailscale DNS identity.')
    if trailing_dot:
        if not value.endswith('.'):
            raise ValueError('Unknown Tailscale DNS identity.')
        value = value[:-1]
    labels = value.lower().split('.')
    if not labels or any(not re.fullmatch(r'[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?', x)
                         for x in labels):
        raise ValueError('Unknown Tailscale DNS identity.')
    return tuple(labels)


class _StatusDevice(dict):
    """Dictionary-compatible device; volatile proof is not serialized."""
    __slots__ = ('status_epoch',)


def _member_node(node, tail, suffix):
    # These are daemon netmap fields. HostName is only a display label.
    if not isinstance(node, dict) or node.get('InNetworkMap') is not True:
        return None
    if node.get('Online') is not True or node.get('Expired', False) is not False:
        return None
    # Both sharing indicators are omitted for their zero values in v1.106.6;
    # their absence alone does not prove membership. Require the FQDN too.
    if node.get('ShareeNode', False) is not False:
        return None
    sharer = node.get('AltSharerUserID', 0)
    if type(sharer) is not int or sharer != 0:
        return None
    labels = _dns_labels(node.get('DNSName'), trailing_dot=True)
    if len(labels) != len(suffix) + 1 or labels[1:] != suffix:
        return None
    key = node.get('PublicKey')
    if (not isinstance(key, str) or not re.fullmatch(r'nodekey:[0-9a-fA-F]{64}', key)
            or key.lower() == 'nodekey:' + '0' * 64):
        return None
    if type(node.get('UserID')) is not int or node['UserID'] <= 0:
        return None
    # The app currently uses IPv4 direct transport. Ambiguous addresses must
    # not be silently reduced to one. IPv6-only peers need separate support.
    raw_ips = node.get('TailscaleIPs')
    if not isinstance(raw_ips, list):
        return None
    ips = [ipaddress.ip_address(x) for x in raw_ips if isinstance(x, str)]
    if len(ips) != len(raw_ips) or len(set(ips)) != len(ips):
        return None
    v4 = [ip for ip in ips if isinstance(ip, ipaddress.IPv4Address)
          and ip in quicknet.TAIL]
    if len(v4) != 1:
        return None
    device = _online(node, tail)
    if not device or device['ip'] != str(v4[0]):
        return None
    # Volatile comparison token: no new identity material is persisted.
    # _device still whitelists the original saved fields.
    device = _StatusDevice(device)
    device.status_epoch = hashlib.sha256(
        pool.as_json([tail, list(suffix), device['id'], device['user'],
                      device['ip'], key.lower()])).hexdigest()
    return device


def status_binding(device):
    epoch = getattr(device, 'status_epoch', None)
    if not isinstance(epoch, str) or not re.fullmatch(r'[0-9a-f]{64}', epoch):
        raise ValueError('Unverified Tailscale status identity.')
    return _binding(_device(device)) + (epoch,)


def parse_snapshot(state):
    """Conservative membership screening from a trusted daemon status reply.

    Never use this parser on a peer request. The documented local status is
    not independent proof of an incoming transport's authenticated identity.
    Native peer/interface qualification remains a separate release gate.
    """
    try:
        if (not isinstance(state, dict) or state.get('BackendState') != 'Running'
                or state.get('HaveNodeKey') is not True):
            raise ValueError('Tailscale unavailable.')
        net = state['CurrentTailnet']
        tail = net['StableID']
        if not isinstance(tail, str) or not re.fullmatch(r'[A-Za-z0-9_.-]{1,255}', tail):
            raise ValueError('Unknown tailnet identity.')
        suffix = _dns_labels(net['MagicDNSSuffix'], trailing_dot=False)
        if len(suffix) < 2:
            raise ValueError('Unknown tailnet DNS identity.')
        self_node = state['Self']
        own = _member_node(self_node, tail, suffix)
        if not own:
            raise ValueError('Local identity unavailable.')
        own['is_owner'] = _is_owner(self_node)
        users = state.get('User')
        if isinstance(users, dict):
            me = users.get(str(self_node.get('UserID')))
            if isinstance(me, dict) and isinstance(me.get('LoginName'), str):
                own['login'] = me['LoginName'][:100]
        raw_peers = state['Peer']
        if raw_peers is None:
            raw_peers = {}
        if not isinstance(raw_peers, dict):
            raise ValueError('Unknown peer inventory.')
        peers, ids, ips = [], {own['id']}, {own['ip']}
        for map_key, node in raw_peers.items():
            # An offline or foreign map entry must not make an eligible
            # identity ambiguous. Refuse collisions before screening.
            if isinstance(node, dict):
                claimed_id = node.get('ID')
                if isinstance(claimed_id, str) and claimed_id:
                    if claimed_id in ids:
                        raise ValueError('Ambiguous Tailscale device identity.')
                    ids.add(claimed_id)
                raw_addresses = node.get('TailscaleIPs')
                claimed_ips = set()
                if isinstance(raw_addresses, list):
                    for raw in raw_addresses:
                        try:
                            addr = ipaddress.IPv4Address(raw)
                            if isinstance(raw, str) and addr in quicknet.TAIL:
                                claimed_ips.add(str(addr))
                        except (ValueError, TypeError):
                            continue
                if claimed_ips & ips:
                    raise ValueError('Ambiguous Tailscale device identity.')
                ips.update(claimed_ips)
            try:
                peer = _member_node(node, tail, suffix)
            except (AttributeError, TypeError, ValueError):
                continue
            if not peer:
                continue
            if map_key != node.get('PublicKey'):
                raise ValueError('Inconsistent Tailscale peer map.')
            peers.append(peer)
        return own, sorted(peers, key=lambda d: (d['name'].lower(), d['ip']))
    except (AttributeError, KeyError, TypeError, ValueError):
        raise RuntimeError('Could not verify tailnet identity. Check Tailscale and refresh.') from None


def snapshot():
    return parse_snapshot(quicknet._status())


class RouteCatalog:
    """Pure volatile route bindings; the owning caller holds its lock."""
    def __init__(self):
        self.generation = 0
        self.own = None
        self.entries = {}

    def begin(self):
        self.generation += 1
        return self.generation

    def clear(self, generation=None):
        if generation is not None and generation != self.generation:
            return False
        self.generation += 1
        self.own = None
        self.entries = {}
        return True

    def publish(self, generation, own, peers, found):
        if generation != self.generation:
            return False
        roster = {p['ip']: status_binding(p) for p in [own, *peers]}
        own_binding = status_binding(own)
        entries = {mid: (meta, roster[meta[1]]) for mid, meta in found.items()
                   if meta[1] in roster}
        self.own, self.entries = own_binding, entries
        return True

    def resolve(self, model_id, own, peers):
        if self.own != status_binding(own):
            raise RuntimeError('Local Tailscale identity changed.')
        entry = self.entries.get(model_id)
        if not entry:
            raise RuntimeError('Host offline.')
        meta, binding = entry
        current = next((p for p in [own, *peers] if p['ip'] == meta[1]), None)
        if current is None or status_binding(current) != binding:
            raise RuntimeError('Host identity changed.')
        return meta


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
        pool.atomic_json(path, dict(own=_device(own), peer=_device(peer), role=role, decision=decision))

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
                return peer, saved['decision']
        except (TypeError, ValueError, KeyError):
            pass
        raise RuntimeError('Saved pairing is invalid. Remove it before reconnecting.')

    def trusted(self, own, peer, role):
        try:
            saved = self._read(self._file(own, peer, role), own, role)
            return saved is not None and saved[1] == 'approved' and _binding(saved[0]) == _binding(peer)
        except (ValueError, RuntimeError, pool.PoolError, OSError):
            return False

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
        return sorted((p for p in peers if p), key=lambda p: (p[0]['name'].lower(), p[0]['ip']))

    def forget(self, own, peer, role):
        path = self._file(own, peer, role)
        pool.private_dir(self.root, create=False)
        try:
            pool.verify_private(path, 'file')
            path.unlink()
        except FileNotFoundError:
            pass
