"""Check the V4 client's ordinary and streaming protocol against a local LM Studio test model."""

import argparse
import json
from pathlib import Path
from time import perf_counter
from urllib.request import ProxyHandler, Request, build_opener

from n_crash.ai_assistant import Endpoint, ask, discover_models
from scripts.v4_audit import write_json


def main(output, model):
    endpoint = Endpoint("LM Studio", "http://127.0.0.1:1234/v1", model,
                        timeout=120, output_tokens=32, enabled=True)
    if model not in discover_models(endpoint, key=""):
        raise ValueError("The specified local test model was absent from model discovery.")
    start = perf_counter()
    ordinary = ask(endpoint, "", test=True, key="")
    ordinary_seconds = perf_counter() - start
    previews = []
    start = perf_counter()
    streamed = ask(endpoint, "Reply with two short lines. Put OK on the first line and READY on the second.",
                   stream=True, key="", on_preview=previews.append)
    stream_seconds = perf_counter() - start
    url, _ = endpoint.validate()
    request = Request(url, headers={"Content-Type": "application/json", "Accept": "text/event-stream"},
                      data=json.dumps({"model": model, "messages": [{"role": "user", "content": "Reply with OK."}],
                                       "max_tokens": 32, "stream": True}).encode())
    with build_opener(ProxyHandler({})).open(request, timeout=120) as response:
        event_stream = response.headers.get_content_type() == "text/event-stream"
        body = response.read(100_000)
    events = [line for line in body.splitlines() if line.startswith(b"data: ")
              and line.removeprefix(b"data: ") != b"[DONE]"]
    if not ordinary.strip() or not streamed.strip() or not event_stream or not events or b"data: [DONE]" not in body:
        raise ValueError("The local model did not return both JSON and streamed content.")
    write_json(output, {"scope": "Installed LM Studio on 127.0.0.1. No project records were sent.",
                       "model_id": model, "configured_output_tokens": endpoint.output_tokens, "model_discovered": True,
                       "ordinary_json": True, "ordinary_seconds": ordinary_seconds, "ordinary_character_count": len(ordinary),
                       "sse_stream": True, "wire_sse_events": len(events), "stream_previews": len(previews), "stream_seconds": stream_seconds,
                       "stream_character_count": len(streamed)})


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("output", type=Path)
    parser.add_argument("model")
    args = parser.parse_args()
    main(args.output, args.model)
