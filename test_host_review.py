# SPDX-License-Identifier: AGPL-3.0-only
# Author/Maintainer: Ace6Rings (AI-assisted development)
"""Host consent regressions: full bounded display, exact tickets, cold refusal."""
import concurrent.futures
import json
import queue
import threading
import unittest
from unittest.mock import Mock, patch

import coordinated_ui
import device_link
import device_wire
import host_review as review
import managed_engine
import managed_host_ui
import quickhost
from coordinator_gateway import NotDispatched, estimate_input


def request(content):
    return dict(action='chat', model='qwenpool/local-model', receipt=True,
                caller_alias='device-123456abcdef',max_tokens=32,
                messages=[{'role':'user','content':content}])


def escaped_long_request():
    # Fits the existing 4096 estimated UTF-8 input budget, but expands well
    # beyond both formerly truncated native previews.
    return request('\x00'*2900+'\u202e\x1b😀\nEND-OF-COMPLETE-REVIEW')


class HostReview(unittest.TestCase):
    def test_complete_ascii_review_contains_exact_fields_and_tail(self):
        req=escaped_long_request()
        self.assertLessEqual(estimate_input(req['messages']),4096)
        self.assertGreater(len(review.managed_text(req)),16000)
        rendered=review.managed_text(req)
        self.assertIn('END-OF-COMPLETE-REVIEW',rendered)
        self.assertIn('\\u202e',rendered)
        self.assertIn('\\u0000',rendered)
        self.assertTrue(rendered.isascii())
        self.assertNotIn('\x00',rendered)
        obj=json.loads(rendered)
        self.assertEqual(obj['messages'],req['messages'])
        self.assertEqual(obj['model'],req['model'])
        self.assertEqual(obj['max_output_tokens'],req['max_tokens'])
        self.assertEqual(obj['caller_device_alias (coordinator-asserted; not verified person or bearer origin)'],req['caller_alias'])

    def test_raw_and_final_representation_limits(self):
        self.assertIsNone(review.managed_text(request('a'*(review.MAX_REVIEW_BYTES+1))))
        # Raw characters fit, but escaped representation does not.
        req=request('\x00'*12000)
        self.assertLess(len(req['messages'][0]['content']),review.MAX_REVIEW_BYTES)
        self.assertIsNone(review.managed_text(req))

    def test_decline_and_timeout_never_start_managed_backend(self):
        for req,timeout in ((request('\x00'*12000),.1),(request('short'),.01)):
            with self.subTest(timeout=timeout):
                adapter=Mock()
                managed=managed_engine.Managed(adapter,enabled=True)
                stop=threading.Event();events=[];answers=queue.Queue()
                with patch.object(device_wire,'_local') as backend:
                    with self.assertRaises(NotDispatched):
                        managed.reviewed_complete(req,lambda:True,lambda q,a:review.ask_managed(q,a,stop,lambda k,v:events.append((k,v)),answers,timeout=timeout))
                adapter.start_verified_profile.assert_not_called()
                backend.assert_not_called()
                self.assertTrue(any(kind=='status' for kind,_ in events))
                if timeout==.1:self.assertFalse(any(kind=='review' for kind,_ in events))
                else:
                    self.assertEqual(events[0][1][0],events[-1][1])
                    self.assertEqual(events[-1][0],'review-clear')

    def test_final_authorization_crossing_deadline_or_stop_declines(self):
        for late_stop in (False,True):
            with self.subTest(late_stop=late_stop):
                now=[10.];calls=[0]
                stop=threading.Event();decisions=queue.Queue()
                def authorized():
                    calls[0]+=1
                    if calls[0]==3:
                        if late_stop:stop.set()
                        else:now[0]=11.
                    return True
                def emit(k,v):
                    if k=='review':decisions.put((v[0],True))
                with patch.object(review.time,'monotonic',side_effect=lambda:now[0]):
                    self.assertFalse(review.ask_managed(request('bounded'),authorized,stop,emit,decisions,timeout=.2))
                self.assertEqual(calls[0],3)

    def test_stale_ticket_does_not_approve_next_managed_job(self):
        stop=threading.Event();answers=queue.Queue();events=[]
        def first(k,v):
            events.append((k,v))
        self.assertFalse(review.ask_managed(request('first'),lambda:True,stop,first,answers,timeout=.01))
        first_ticket=events[0][1][0]
        answers.put((first_ticket,True))
        answers.put(True)
        def second(k,v):
            if k=='review':
                self.assertNotEqual(v[0],first_ticket)
                answers.put((v[0],False))
        self.assertFalse(review.ask_managed(request('second'),lambda:True,stop,second,answers,timeout=.1))

    def test_owner_tick_complete_and_ticket_clear(self):
        owner=coordinated_ui.Owner.__new__(coordinated_ui.Owner)
        owner.stop=threading.Event();owner.local_gateway=None
        owner.key_events=queue.Queue();owner.key_service=None
        owner._local_demo=False;owner._managed_profile=object();owner._managed_review_id=None
        owner.review_events=queue.Queue();owner.review_answers=queue.Queue()
        owner.review=Mock();owner.approve_btn=Mock();owner.decline_btn=Mock()
        text=review.managed_text(escaped_long_request())
        with patch.object(coordinated_ui.hub_ui.Dashboard,'tick'):
            owner.review_events.put(('review',('B',text)));owner.tick()
            owner.review.insert.assert_called_once_with('end',text)
            owner.review_events.put(('review-clear','A'));owner.tick()
            self.assertEqual(owner._managed_review_id,'B')
            owner.answer(True);owner.answer(True)
        self.assertEqual(owner.review_answers.get_nowait(),('B',True))
        self.assertTrue(owner.review_answers.empty())

    def test_remote_tick_complete_and_ticket_clear(self):
        host=managed_host_ui.ManagedHost.__new__(managed_host_ui.ManagedHost)
        host.win=Mock();host.events=queue.Queue();host.decisions=queue.Queue();host.pending=None
        host.review=Mock();host.yes=Mock();host.no=Mock()
        text=review.managed_text(escaped_long_request())
        host.events.put(('review',('B',text)));host.events.put(('review-clear','A'))
        host.tick()
        host.review.insert.assert_called_once_with('end',text)
        self.assertEqual(host.pending,'B')
        host.answer(True);host.answer(True)
        self.assertEqual(host.decisions.get_nowait(),('B',True))
        self.assertTrue(host.decisions.empty())

    def test_sink_refuses_unbounded_or_unescaped_text(self):
        for text in ('x'*(review.MAX_REVIEW_BYTES+1),'\u202e','\x00'):
            widget,yes,no=Mock(),Mock(),Mock()
            self.assertFalse(review.display(widget,text,yes,no))
            widget.insert.assert_not_called()
            yes.configure.assert_called_once_with(state='disabled')
            no.configure.assert_called_once_with(state='disabled')

    def test_synthetic_tagged_transition_ignores_old_and_bare_answers(self):
        def pending(job):
            return {'id':job,'request':{'model':'qwenpool/demo','messages':[{'role':'user','content':'hello'}],'max_tokens':16}}
        current=[pending('A')]
        worker=Mock();worker.state.side_effect=lambda:{'pending':current[0]}
        stop=threading.Event();answers=queue.Queue();events=[]
        def approve(data):current[0]=None
        worker.approve.side_effect=approve
        def emit(k,v):
            events.append((k,v))
            if k=='review' and v[0]=='A':
                current[0]=pending('B')
                answers.put(('A',True))
                answers.put(True)
            elif k=='review' and v[0]=='B':
                answers.put(('B',False))
            elif k=='review-clear' and v=='B':stop.set()
        thread=threading.Thread(target=device_link.host_loop,args=(worker,lambda:True,emit,stop,answers),kwargs={'tagged_reviews':True},daemon=True)
        thread.start()
        try:
            thread.join(3)
            self.assertFalse(thread.is_alive())
            worker.approve.assert_called_once_with({'id':'B','allow':False})
            self.assertIn(('review-clear','A'),events)
        finally:stop.set();thread.join(2)

    def test_synthetic_oversize_never_approves_or_presents_partial(self):
        worker=Mock()
        worker.state.return_value={'pending':{'id':'job','request':{'messages':[{'role':'user','content':'\x00'*12000}]}}}
        stop=threading.Event();events=[]
        def emit(k,v):
            events.append((k,v))
            stop.set()
        device_link.host_loop(worker,lambda:True,emit,stop,queue.Queue(),tagged_reviews=True)
        worker.approve.assert_called_once_with({'id':'job','allow':False})
        self.assertEqual(events,[('status',review.REVIEW_REFUSED)])

    def test_actual_synthetic_gateway_full_review_and_tagged_approval(self):
        with quickhost.start_host(real=False,shared=False,ui_consent=True) as (worker,_,port,token,*_):
            stop=threading.Event();events=queue.Queue();answers=queue.Queue()
            runner=threading.Thread(target=device_link.host_loop,args=(worker,lambda:True,lambda k,v:events.put((k,v)),stop,answers),kwargs={'tagged_reviews':True},daemon=True)
            runner.start()
            try:
                req=escaped_long_request()
                # Escapes inflate this particular synthetic worker's own
                # token estimate. Use a shorter, still >4k display fixture.
                req['messages'][0]['content']='a'*4200+'END-OF-COMPLETE-REVIEW'
                req['model']='qwenpool/demo'
                with concurrent.futures.ThreadPoolExecutor(1) as ex:
                    future=ex.submit(device_wire._local,req,token,release_mode=worker.release_mode,gateway_port=port)
                    kind,value=events.get(timeout=6)
                    self.assertEqual(kind,'review')
                    ticket,text=value
                    self.assertGreater(len(text),4000)
                    self.assertIn('END-OF-COMPLETE-REVIEW',text)
                    self.assertEqual(json.loads(text)['request']['messages'],req['messages'])
                    answers.put((ticket,True))
                    result=future.result(timeout=10)
                    self.assertIn('Synthetic quickstart passed',result['reply'])
                    denied=ex.submit(device_wire._local,req,token,release_mode=worker.release_mode,gateway_port=port)
                    while True:
                        kind,value=events.get(timeout=6)
                        if kind=='review':break
                    self.assertNotEqual(value[0],ticket)
                    answers.put((value[0],False))
                    # Synthetic legacy gateway decline is a generic error, NOT
                    # a receipt-qualified not_dispatched accounting claim.
                    self.assertEqual(denied.result(timeout=10),{'error':device_wire._FAILED})
            finally:stop.set();runner.join(3)


if __name__=='__main__':
    unittest.main()
