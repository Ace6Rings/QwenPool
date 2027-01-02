# SPDX-License-Identifier: AGPL-3.0-only
# Author/Maintainer: Ace6Rings (AI-assisted development)
"""Interactive caller for a local QwenPool gateway or loopback tunnel."""
import getpass
import http.client
import json
import re
import sys

import pilot


def _display(value):
    # A model or peer must not issue terminal control sequences.
    return ''.join(c for c in value if c.isprintable() or c in '\n\t')


def _request(port, token, path, payload=None):
    if not re.fullmatch(r'[A-Za-z0-9_-]{43}', token):
        raise RuntimeError('Paste the full individual caller token from the host.')
    try:
        status, raw = pilot.call(port, path, token, payload, timeout=300 if payload else 10)
    except TimeoutError:
        raise RuntimeError('Timed out. Check the host before retrying. A job may still be running.') from None
    except (OSError, http.client.HTTPException):
        raise RuntimeError('Cannot reach QwenPool. Check the host session and Tailscale connection.') from None
    if status == 401:
        raise RuntimeError('Caller token rejected. Ask the host for a current invitation.')
    try:
        data = json.loads(raw)
        if status != 200:
            message = data['error']['message']
            if isinstance(message, str):
                raise RuntimeError(_display(message[:300]))
        elif isinstance(data, dict):
            return data
    except (ValueError, KeyError, TypeError, RecursionError):
        pass
    raise RuntimeError(f'Unexpected gateway response (HTTP {status}). Check the selected host.')


def _model(port, token):
    rows = _request(port, token, '/v1/models').get('data')
    if not isinstance(rows, list):
        raise RuntimeError('Invalid model list. Check the selected host.')
    models = [row['id'] for row in rows if isinstance(row, dict)
              and isinstance(row.get('id'), str) and row['id'].startswith('qwenpool/')]
    # The gateway also advertises a routing alias for a single worker.
    if not models:
        raise RuntimeError('No models available. Ask the host to resume sharing and check your grant.')
    if len(models) == 1:
        return models[0]
    if len(models) == 2 and 'qwenpool/auto' in models:
        return next(m for m in models if m != 'qwenpool/auto')
    for number, model in enumerate(models, 1):
        print(f'{number}. {_display(model)}')
    while True:
        choice = input('Model number (Enter for first): ').strip() or '1'
        if choice.isdecimal() and len(choice) <= 6 and 1 <= int(choice) <= len(models):
            return models[int(choice)-1]
        print('Choose a number from the list.')


def _complete(port, token, model, messages):
    data = _request(port, token, '/v1/chat/completions',
                    dict(model=model, messages=messages, stream=False))
    try:
        reply = data['choices'][0]['message']['content']
        if isinstance(reply, str) and reply.strip():
            return reply
    except (KeyError, IndexError, TypeError):
        pass
    raise RuntimeError('No text returned. Check the model and its output limit.')


def ask(port, token, model, prompt):
    """Send one independent prompt and return the model's text."""
    return _complete(port, token, model, [dict(role='user', content=prompt)])


def chat(port, token=None, reviewer=None):
    """Keep conversation history in memory for this connection only."""
    try:
        if token is None:
            if not sys.stdin.isatty():
                raise RuntimeError('Open an interactive console to enter your caller token privately.')
            token = getpass.getpass('Paste caller token (hidden): ').strip()
        model = _model(port, token)
        print('Connected to', _display(model))
        print('The host sees this conversation. Use /new to clear history or /exit to leave.')
        history = []
        while True:
            prompt = input('You > ').strip()
            if prompt.lower() == '/exit':
                return
            if prompt.lower() == '/new':
                history.clear()
                print('History cleared.')
                continue
            if not prompt:
                continue
            print('Waiting for host approval and reply...', flush=True)
            messages = history + [dict(role='user', content=prompt)]
            try:
                if reviewer is None:
                    reply = _complete(port, token, model, messages)
                else:
                    from concurrent.futures import ThreadPoolExecutor, wait
                    with ThreadPoolExecutor(1) as executor:
                        task = executor.submit(_complete, port, token, model, messages)
                        while not wait([task], timeout=.1).done:
                            reviewer()
                        reply = task.result()
            except RuntimeError as error:
                print('Request failed:', error)
                continue
            print('Assistant >', _display(reply))
            history = messages + [dict(role='assistant', content=reply)]
    except (EOFError, KeyboardInterrupt):
        print('Left chat.')
