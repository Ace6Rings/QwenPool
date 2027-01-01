# SPDX-License-Identifier: AGPL-3.0-only
# Author/Maintainer: Ace6Rings (AI-assisted development)
"""Read-only, role-aware setup guidance. No installer or security changes."""
from dataclasses import dataclass
import argparse
import json
import os
from pathlib import Path
import sys

import identity
import pool

ROLES=('user','host','coordinator')

GUIDES={
 'user':(
  'Join the private Tailscale network with its official client. The owner must approve this device in Tailscale AND approve its Caller role in QwenPool.',
  'Open the User role, then Coordinated caller. Refresh, select the coordinator whose device ID you verified with the owner, and choose Approve coordinator. Do not approve an unfamiliar device.',
  'Keep the default local port unless it is busy. Select Start and wait for the connection to be verified. Select Auto for the recommended model; use a named model only when explicitly needed.',
  'Choose Generate coordinator key, or use an existing authorized key. Choose Use key in chat for the built-in chat, or copy the displayed Base URL and key into your OpenAI-compatible app. Keep the key private; use a separate disposable key for testing. The local adapter must remain running.',
  'Try a harmless prompt, confirm receipt from an approved host and check usage with the owner. Revoke a lost or unused key. Closing the local adapter does not revoke central keys.',
  'Phone/browser access is a separate private transport qualification; do not use public port forwarding or a local 127.0.0.1 URL on a different device.',
 ),
 'host':(
  'Join the approved private Tailscale network. Ask the owner to approve this device as a Host in QwenPool; network membership alone is not enough.',
  'Open the Host role, then Coordinated host. Refresh and select the exact coordinator device ID. Approve only that coordinator. Start the synthetic demo first and approve only the harmless expected test request.',
  'For qualified on-demand inference, stop the demo and open Managed host instead. Choose an independently verified private model profile, configure local usage limits and idle unload time, and Start sharing. The model stays cold until an approved request arrives.',
  'For an already-running engine, use the separately verified dedicated llama.cpp-compatible server, local API key, loopback binding, /slots and accurate context/output limits. Never reuse a caller key.',
  'Review actual requests and caller labels; decline anything unexpected. Stop sharing whenever you need your machine. If release is uncertain, inspect the owned backend before restarting; do not erase state or bypass permissions.',
 ),
 'coordinator':(
  'Only a verified owner of the private Tailscale network can run the coordinator. Invite and approve exact devices through the official Tailscale administration console.',
  'Use default-deny, distinct Host/Caller roles, and only the ports needed by this reviewed build. Do not enable automatic same-tailnet access or a public listener.',
  'Open Coordinator, then Open coordinated owner. Start with the synthetic demo and session-only keys for a first harmless local test; select No for persistent keys unless needed.',
  'Refresh the device list, verify each device ID with its owner and approve its actual Host or Caller role. Revoke departed devices. The participants must also approve this coordinator locally.',
  'Use Create own session key for a local test, or have an approved caller generate its own coordinator key. Review the host request and verify key origin, age and usage. Do not share administrator credentials or device configuration.',
  'After the local test passes, qualify one other authorized device at a time. Direct legacy routing is not a substitute for coordinator-key accounting. Keep the preview private until native cross-device validation passes.',
 )
}
@dataclass(frozen=True)
class Check:
 code:str
 level:str
 title:str
 action:str

def _check_state(path):
    # No directory creation, reading keys, chmod or ACL repair. Report only
    # fixed categories, not paths or exception strings.
    try:
        path.lstat()
    except FileNotFoundError:
        return Check('state_new','info','Private state not created','First launch provisions its own per-account private folder. Do not copy another user’s state.')
    except OSError:
        return Check('state_unreadable','block','Cannot inspect private state','Run under your original normal account. Ask the owner to inspect the local folder; do not loosen permissions.')
    try:
        pool.private_dir(path,create=False)
        return Check('state_ok','pass','Private state owner and permissions verified','No action needed.')
    except (OSError,pool.PoolError):
        return Check('state_permissions','block','Private state owner or permissions not verified','Use the same non-admin Windows/Linux account that installed QwenPool. Use the official per-user launcher to provision a new folder; leave unverified state intact.')

def inspect(role, *, snapshot=identity.snapshot, state_root=None):
    if role not in ROLES:raise ValueError('Invalid setup role')
    checks=[]
    if sys.platform.startswith('linux') or sys.platform=='win32':
        checks.append(Check('platform','pass','Supported platform family','Native release compatibility must still be verified for this build.'))
    else:
        checks.append(Check('platform','warn','Platform not natively qualified','Use a verified Windows or Linux build.'))
    root=Path(state_root) if state_root is not None else pool.default_state('worker').parent.parent
    checks.append(_check_state(root/'QwenPoolDevices'))
    if role=='host':
        checks.append(_check_state(root/'QwenPoolQuick'))
        checks.append(_check_state(root/'QwenPool'/'managed-host-v1'))
    elif role=='coordinator':checks.append(_check_state(root/'QwenPool'/'coordinator-keys-v2'))
    try:
        own,peers=snapshot()
        if not isinstance(own,dict) or not isinstance(peers,list) or not own.get('id'):
            raise RuntimeError('unverified')
    except Exception:
        checks.append(Check('tailscale','block','Tailscale identity unavailable','Install the official Tailscale client if missing, open it, sign in, confirm it is connected and device-approved, then rerun. On Windows, use the normal account and check that the Tailscale service is running. Do not enable sudo or public access.'))
    else:
        checks.append(Check('tailscale','pass','Live Tailscale identity verified','Network and application role permissions are still checked separately.'))
        if role=='coordinator':
            if own.get('is_owner') is not True:
                checks.append(Check('owner','block','Coordinator requires tailnet owner','Choose Caller or Host, or ask the tailnet owner to manage approvals.'))
            else: checks.append(Check('owner','pass','Tailnet owner verified','Approve specific roles in the coordinator and keep automatic access off.'))
        if not peers:
            checks.append(Check('peers','warn','No other online devices','Ask your approved peer to connect Tailscale and open QwenPool; then refresh. You can still run a local synthetic check.'))
        else:
            checks.append(Check('peers','info',f'{len(peers)} online device(s) visible','Visibility is not authorization and does not prove an inference connection.'))
    if role=='host':
        checks.append(Check('engine','info','Real engine not checked','Start the synthetic demo first. Use Managed host only with a verified dedicated model profile.'))
    if role=='user':
        checks.append(Check('key','info','Key and gateway not checked','Start Coordinated caller, generate a disposable coordinator key and test a harmless authorized request.'))
    return checks

def render(role,checks):
    labels={'pass':'OK','block':'ACTION REQUIRED','warn':'CHECK','info':'NEXT'}
    lines=['QwenPool setup — '+{'user':'Caller','host':'Host','coordinator':'Coordinator'}[role], 'Read-only diagnostic. Nothing was installed or changed.','']
    for c in checks:lines += [f'{labels[c.level]}: {c.title}',f'  {c.action}','']
    lines.append('First connection:')
    lines.extend(f'{i}. {step}' for i,step in enumerate(GUIDES[role],1))
    return '\n'.join(lines)

def main(argv=None):
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument('--role',choices=ROLES,default='user')
    p.add_argument('--json',action='store_true')
    args=p.parse_args(argv)
    checks=inspect(args.role)
    if args.json:
        print(json.dumps({'role':args.role,'checks':[c.__dict__ for c in checks],'guide':GUIDES[args.role]},ensure_ascii=True))
    else:print(render(args.role,checks))
    return 2 if any(c.level=='block' for c in checks) else 0

if __name__=='__main__':raise SystemExit(main())
