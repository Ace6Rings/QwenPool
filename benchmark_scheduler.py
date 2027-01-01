# SPDX-License-Identifier: AGPL-3.0-only
# Author/Maintainer: Ace6Rings (AI-assisted development)
"""Measure synthetic fleet scheduling only, with disposable loopback gateway state.

No model inference, real workers, remote peers, credentials, or accelerator work.
Compare the identical script at two source revisions with --repetitions 3.
"""
import argparse
import concurrent.futures as cf
import json
import statistics
import threading
import time

from test_fleet import Fleet
from test_pool import call_http, request, server


def run():
    fleet=Fleet();fleet.project("fixture")
    try:
        fleet.c.set_policy({"reserved_critical_slots":0,"owner_confirmed":True})
        for i in range(8):
            fleet.add("node"+str(i),60+i,["interactive","critical"],
                      backend=lambda *_:{"choices":[{"message":{"content":"ok"}}]})
        gateway=server(fleet.c,"gateway");fleet.servers.append(gateway)
        entered=threading.Event();release=threading.Event()
        def blocked(_jid):
            entered.set()
            if not release.wait(5):raise RuntimeError("fixture timeout")
        def one():
            t=time.monotonic()
            status,raw,_=call_http(gateway.server_port,"POST","/v1/chat/completions",
                                   request("qwenpool/auto",max_tokens=16),
                                   token=fleet.projects["fixture"]["token"])
            if status!=200 or json.loads(raw)["choices"][0]["message"]["content"]!="ok":
                raise RuntimeError("incorrect synthetic response")
            return time.monotonic()-t
        with cf.ThreadPoolExecutor(max_workers=8) as executor:
            earlier=executor.submit(fleet.c.run_job,"fixture",request("qwenpool/critical",max_tokens=16),
                                    on_admitted=blocked,wait_timeout=6)
            try:
                if not entered.wait(3):raise RuntimeError("fixture admission timeout")
                t=time.monotonic()
                later=[executor.submit(one) for _ in range(7)]
                time.sleep(1.0)
                before=sum(future.done() for future in later)
            finally:release.set()
            latencies=[future.result(timeout=6) for future in later]
            earlier.result(timeout=6)
        return {"completed_before_earlier_handler_release":before,"later_requests":7,
                "fixed_delay_s":1.0,"all_correct":True,
                "median_later_latency_s":statistics.median(latencies),
                "max_later_latency_s":max(latencies),"batch_wall_s":time.monotonic()-t}
    finally:fleet.close()


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--repetitions",type=int,default=3,choices=range(1,11))
    args=parser.parse_args()
    print(json.dumps([run() for _ in range(args.repetitions)],indent=2))


if __name__=="__main__":main()
