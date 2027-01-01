# SPDX-License-Identifier: AGPL-3.0-only
# Author/Maintainer: Ace6Rings (AI-assisted development)
"""Single-session local host with a fresh coordinator and one caller grant."""
import contextlib
import getpass
import http.client
import json
import os
from pathlib import Path
import sys
import tempfile
import time

import demo_model
import pilot
import pool


class ReviewWorker(pool.Worker):
    def resume(self, d, check_revision=False):
        if d.get("session"):
            raise pool.PoolError("Quick hosting requires review for each request.")
        return super().resume(d, check_revision)


def dedicated_model():
    print("Use a dedicated local llama.cpp server with an API key and /slots.")
    port = int(input("Local llama.cpp port [8096]: ").strip() or "8096")
    endpoint = f"http://127.0.0.1:{port}/v1"
    pool.local_url(endpoint)
    pilot.require(sys.stdin.isatty(), "Enter the server key in an interactive console.")
    key = getpass.getpass("Local server key (hidden, stored in private worker settings): ").strip()
    pilot.require(key and key.isascii() and key.isprintable() and len(key) <= 4096,
                  "Enter a valid local server key.")
    conn = http.client.HTTPConnection("127.0.0.1", port, timeout=5)
    try:
        conn.request("GET", "/v1/models", headers={"Authorization": "Bearer " + key})
        with conn.getresponse() as reply:
            pilot.require(reply.status == 200, "Check the local server key and /v1/models endpoint.")
            raw = reply.read(262145)
            pilot.require(len(raw) <= 262144, "Local model list too large.")
    finally:
        conn.close()
    result = json.loads(raw)
    rows = result.get("data") if isinstance(result, dict) else None
    pilot.require(isinstance(rows, list) and len(rows) == 1 and isinstance(rows[0], dict),
                  "Use a dedicated server advertising exactly one model.")
    model = pool.require_text(rows[0].get("id"), "model ID", 256)
    print("Found exact backend model ID",ascii(model))
    import device_wire
    choices=[x.removeprefix('qwenpool/') for x in device_wire._REAL_MODELS]
    print("Choose an owner-confirmed alias (not a benchmark or model fingerprint):",", ".join(choices))
    alias=input("Model alias [local-model]: ").strip() or "local-model"
    pilot.require(alias in choices,"Choose a supported exact model alias.")
    context = int(input("Usable context tokens per slot [4096]: ").strip() or "4096")
    settings = dict(endpoint=endpoint, model=model, local_api_key=key, alias=alias,
                    context=context, max_tokens=512, max_seconds=180, efforts=[])
    pool.backend_idle("llama-slots", settings, time.monotonic() + 4)
    return settings


@contextlib.contextmanager
def start_host(real=False, shared=False, *, ui_consent=False,local_settings=None):
    with contextlib.ExitStack() as stack:
        if real:
            root = pool.default_state("worker").parent.parent / "QwenPoolQuick"
            if local_settings is None:
                settings=dedicated_model()
            else:
                if ui_consent is not True or not isinstance(local_settings,dict):
                    raise RuntimeError('Explicit owner consent required for a managed engine.')
                settings=dict(local_settings)
                pool.backend_idle('llama-slots',settings,time.monotonic()+4)

        else:
            if local_settings is not None:raise RuntimeError('Managed settings require a real dedicated engine.')
            temporary = stack.enter_context(tempfile.TemporaryDirectory(
                prefix="qwenpool-", dir=pilot.BASE.parent if os.name == "nt" else None))
            root = Path(temporary) / "private"
            backend = stack.enter_context(pilot.serving(demo_model.ThreadingHTTPServer(
                ("127.0.0.1", 0), demo_model.DemoHandler)))
            settings = dict(endpoint=f"http://127.0.0.1:{backend}/v1", model="synthetic-demo",
                            alias="demo", context=8192, max_tokens=512, max_seconds=30, efforts=["off"])
            print("Synthetic demo only. No real inference.")
        print("One interactive job at a time. Check the host window for approval settings.")
        if shared and not ui_consent:
            print("Shared session. Use a trusted, single-user device.")
        pilot.require(ui_consent is True or input("Allow this PC to process approved prompts for this session? [y/N] ")
                      .strip().lower() in {"y", "yes"}, "Hosting cancelled.")
        pool.private_dir(root)
        previous = os.environ.get("QWENPOOL_RELEASE_MODE")
        try:
            os.environ["QWENPOOL_RELEASE_MODE"] = "llama-slots" if real else "synthetic"
            worker = ReviewWorker(root / "worker", 0)
        finally:
            if previous is None:
                os.environ.pop("QWENPOOL_RELEASE_MODE", None)
            else:
                os.environ["QWENPOOL_RELEASE_MODE"] = previous
        stack.callback(worker._state_owner.close)
        worker.update(dict(settings, projects=["pilot"], tools=False, consent=True,
                           task_modes=["interactive"]))
        worker.resume({})
        stack.callback(worker.pause)
        worker_port = stack.enter_context(pilot.serving(pool.PoolHTTP(0, worker, "worker")))
        # Coordinator reads its sibling worker's RPC credential. Randomize the
        # coordinator directory so a previous session's grants never return.
        folder = stack.enter_context(tempfile.TemporaryDirectory(dir=root, prefix="session-"))
        coord = pool.Coordinator(Path(folder), 0)
        stack.callback(coord.close)
        gateway = stack.enter_context(pilot.serving(pool.PoolHTTP(18765 if shared else 0, coord, "gateway")))
        admin = stack.enter_context(pilot.serving(pool.PoolHTTP(0, coord, "admin")))
        coord.add_project(dict(id="pilot", scope="Interactive session", allow_share=True))
        token = coord.add_caller(dict(name="Session caller", project="pilot", lanes=["interactive"],
                                     confirmed=True, max_jobs=1))["token"]
        node = coord.add_local(dict(owner_confirmed=True, projects=["pilot"], port=worker_port))
        coord.ping(coord.nodes[node["id"]])
        deadline = time.monotonic() + 6
        while coord.status(coord.nodes[node["id"]]) != "online":
            pilot.require(time.monotonic() < deadline, "Local worker did not come online.")
            time.sleep(.05)
        code, raw = pilot.call(gateway, "/v1/models", token)
        pilot.require(code == 200 and any(row["id"] == "qwenpool/" + settings["alias"]
                                         for row in json.loads(raw)["data"]),
                      "Worker connected but its model was unavailable.")
        yield worker, coord, gateway, token, worker_port, admin
