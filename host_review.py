# SPDX-License-Identifier: AGPL-3.0-only
# Author/Maintainer: Ace6Rings (AI-assisted development)
"""Complete bounded, request-specific host consent. No prompt persistence."""
import json
import queue
import secrets
import time

# Bound the final printable ASCII representation, not the input-token estimate.
MAX_REVIEW_BYTES = 64 * 1024
REVIEW_SECONDS = 120.
REVIEW_REFUSED = 'Request declined before dispatch: complete safe review exceeds the local display limit or is invalid.'


def _raw_bounded(value):
    # Every input string must fit before it is escaped. Bound traversal work
    # too; a long iterable of empty containers cannot bypass the text budget.
    remaining=MAX_REVIEW_BYTES
    stack=[iter((value,))]
    while stack:
        try:item=next(stack[-1])
        except StopIteration:
            stack.pop()
            continue
        remaining-=1
        if isinstance(item,str):remaining-=len(item)
        elif isinstance(item,dict):
            stack.append(iter(item.keys()))
            stack.append(iter(item.values()))
        elif isinstance(item,(list,tuple)):stack.append(iter(item))
        if remaining<0 or len(stack)>256:return False
    return True


def _encode(value):
    if not _raw_bounded(value):return None
    try:
        chunks = []
        size = 0
        for part in json.JSONEncoder(ensure_ascii=True, allow_nan=False, indent=2).iterencode(value):
            size += len(part)  # ASCII only, including escaped Unicode/control characters.
            if size > MAX_REVIEW_BYTES:
                return None
            chunks.append(part)
        return ''.join(chunks)
    except (TypeError, ValueError, RecursionError):
        return None


def managed_text(request):
    import device_wire
    try:
        if not device_wire._allowed(request, allow_receipt=True) or 'max_tokens' not in request:
            return None
        return _encode({
            'caller_device_alias (coordinator-asserted; not verified person or bearer origin)':
                request.get('caller_alias', 'unavailable'),
            'model': request['model'],
            'max_output_tokens': request['max_tokens'],
            'messages': request['messages'],
        })
    except (AttributeError, KeyError, TypeError, ValueError):
        return None


def worker_text(pending):
    try:
        # The synthetic receipt's local worker cannot recover the upstream
        # coordinator alias. The principal below is only the worker-local one.
        return _encode({
            'worker_local_principal (not upstream caller identity)': pending.get('principal'),
            'job_id': pending['id'],
            'request': pending['request'],
        })
    except (AttributeError, KeyError, TypeError):
        return None


def ask_managed(request, authorized, stop, emit, decisions, *, timeout=REVIEW_SECONDS):
    """Return True only for the exact displayed ticket and a live grant."""
    text = managed_text(request)
    if text is None:
        emit('status', REVIEW_REFUSED)
        return False
    if stop.is_set() or not authorized():
        return False
    ticket=secrets.token_hex(12)
    deadline=time.monotonic()+min(REVIEW_SECONDS,max(0.,timeout))
    emit('review',(ticket,text))
    try:
        while not stop.is_set() and authorized():
            remaining=deadline-time.monotonic()
            if remaining<=0:
                emit('status','Request declined before dispatch: manual review timed out.')
                break
            try:
                answer=decisions.get(timeout=min(.2,remaining))
            except queue.Empty:
                continue
            if type(answer) is tuple and len(answer)==2 and answer[0]==ticket:
                if answer[1] is not True or stop.is_set() or time.monotonic()>=deadline:return False
                if not authorized():return False
                # Identity proof itself may stall. Recheck after it returns.
                return not stop.is_set() and time.monotonic()<deadline
        return False
    finally:
        emit('review-clear', ticket)


def display(widget, text, approve, decline):
    """A complete producer-approved display; never leave approval enabled for partial text."""
    approve.configure(state='disabled')
    decline.configure(state='disabled')
    complete = (isinstance(text, str) and 0 < len(text) <= MAX_REVIEW_BYTES
                and all(c == '\n' or 32 <= ord(c) <= 126 for c in text))
    widget.configure(state='normal')
    try:
        widget.delete('1.0', 'end')
        if complete:
            widget.insert('end', text)
            widget.see('1.0')
    finally:
        widget.configure(state='disabled')
    if complete:
        approve.configure(state='normal')
        decline.configure(state='normal')
    return complete
