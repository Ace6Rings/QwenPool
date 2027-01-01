# SPDX-License-Identifier: AGPL-3.0-only
# Author/Maintainer: Ace6Rings (AI-assisted development)
"""Short-lived, one-host sessions for trusted PCs."""
import json
import pool
import quickcall
import quickhost


def review(worker):
    pending = worker.state()['pending']
    if not pending:
        return False
    print('Request for', ascii(pending['model']))
    print(json.dumps(pending['request'], indent=2, ensure_ascii=True))
    answer = input('Run this request? [y/N] ').strip().lower()
    try:
        worker.approve(dict(id=pending['id'], allow=answer in ('yes', 'y')))
    except pool.PoolError as exc:
        print('Could not review request:', exc)
    return True


def run(mode):
    if mode in ('join', 'share'):
        import devices_ui
        return devices_ui.main('host' if mode == 'share' else 'user')
    if mode != 'local':
        raise ValueError('Unsupported mode')
    choice = input('Model: [Enter] simulated test, [R] real dedicated llama.cpp, [Q] cancel: ').strip().lower()
    if choice not in ('', 'r'):
        return
    with quickhost.start_host(real=choice == 'r') as session:
        worker, _, gateway, token, _, _ = session
        return quickcall.chat(gateway, token, reviewer=lambda: review(worker))
