#!/usr/bin/env python3
"""Gatekeeper: a bounty-triage agent traced with Sentry Agent Tracing.

Real model calls (OpenRouter free tier, OpenAI-compatible) + real tools
(make.fun public API). Two modes:
  buggy - tool returns the full raw competition list to the model every turn
  fixed - tool returns a compact top-10 summary
The contrast is what the Sentry traces are meant to expose: token waste.
"""
import argparse, json, os, sys, time, urllib.request, urllib.error

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", ".deps"))
import sentry_sdk
from sentry_sdk.transport import HttpTransport


class CurlTransport(HttpTransport):
    """VM egress: urllib3 direct TLS fails (WRONG_VERSION_NUMBER) and via
    proxy read-times-out; curl through the same proxy works. Send envelopes
    with curl, headers via -K stdin config so the auth key stays off argv."""

    def _send_request(self, body, headers=None, endpoint_type=None, envelope=None):
        import subprocess
        headers = dict(headers or {})
        self._update_headers(headers)
        headers.setdefault("Content-Type", "application/x-sentry-envelope")
        cfg = "".join(f'header = "{k}: {v}"\n' for k, v in headers.items())
        url = self._auth.get_api_url(endpoint_type)
        # body to a temp file; config (with auth) via stdin
        import tempfile
        with tempfile.NamedTemporaryFile(delete=False) as tf:
            tf.write(body if isinstance(body, bytes) else body.encode()); pf = tf.name
        try:
            r = subprocess.run(
                ["curl", "-s", "--max-time", "180", "-K", "-", "-o", "/dev/stderr",
                 "-w", "\n[sentry-curl] HTTP %{http_code}\n",
                 "--data-binary", f"@{pf}", url],
                input=cfg, capture_output=True, text=True)
            sys.stderr.write(r.stdout[-500:] + r.stderr[-500:])
            if r.returncode != 0:
                raise RuntimeError(f"curl transport failed rc={r.returncode}")
        finally:
            os.unlink(pf)

MODEL = os.environ.get("GATEKEEPER_MODEL", "nvidia/nemotron-3-ultra-550b-a55b:free")
API = "https://make.fun/api/competitions?status=open&limit=100"


def http_json(url, payload=None, headers=None):
    # curl for everything: urllib hits IncompleteRead on chunked responses here
    import subprocess
    cmd = ["curl","-s","--max-time","120",url]
    cfg = ""
    for k,v in (headers or {}).items():
        cfg += f'header = "{k}: {v}"\n'
    if payload is not None:
        import tempfile
        with tempfile.NamedTemporaryFile("w",suffix=".json",delete=False) as tf:
            tf.write(json.dumps(payload)); pf=tf.name
        cmd += ["-H","Content-Type: application/json","-d",f"@{pf}"]
    out = subprocess.run(cmd+["-K","-"],input=cfg,capture_output=True,text=True,check=True)
    return json.loads(out.stdout)


# ---- tools -------------------------------------------------------------
def fetch_competitions(mode):
    data = http_json(API)
    items = data.get("items", data if isinstance(data, list) else [])
    free = [i for i in items if not i.get("entryFeeUsd")]
    if mode == "buggy":
        return {"count": len(items), "competitions": items}  # raw dump: the bug
    slim = [{"slug": i.get("slug"), "potUsd": i.get("potUsd"),
             "subs": i.get("submissionCount"), "paidPlaces": i.get("paidPlaces"), "deadline": i.get("deadline")}
            for i in sorted(free, key=lambda x: -float(x.get("potUsd") or 0))[:10]]
    return {"count": len(items), "free_top10_by_pot": slim}


def score_band(pot, subs, paid_places=5):
    ratio = (subs or 0) / max(paid_places, 1)
    verdict = "IN_PAID_BAND" if ratio < 20 else "HOLD" if ratio < 200 else "UNREALISTIC"
    return {"potUsd": pot, "subs": subs, "subs_per_paid_place": round(ratio, 1), "verdict": verdict}


def fetch_detail(slug):
    return http_json(f"https://make.fun/api/competitions/{slug}")


TOOLS = {"fetch_competitions": lambda a: fetch_competitions(a["mode"]),
         "score_band": lambda a: score_band(a["potUsd"], a["subs"]),
         "fetch_detail": lambda a: fetch_detail(a["slug"])}


def run_tool(name, args):
    with sentry_sdk.start_span(name=f"execute_tool {name}", attributes={"sentry.op":"gen_ai.execute_tool"}) as span:
        span.set_attribute("gen_ai.tool.name", name)
        span.set_attribute("gen_ai.tool.call.arguments", json.dumps(args)[:2000])
        try:
            result = TOOLS[name](args)
        except Exception as e:
            span.status="internal_error"
            span.set_attribute("error.type", type(e).__name__)
            sentry_sdk.capture_exception(e)
            result = {"error": f"{type(e).__name__}: {e}"}
        span.set_attribute("gen_ai.tool.call.result", json.dumps(result)[:2000])
        return result


# ---- model -------------------------------------------------------------
def chat(messages, label):
    key = os.environ["OPENROUTER_API_KEY"]
    with sentry_sdk.start_span(name=f"chat {MODEL}", attributes={"sentry.op":"gen_ai.chat"}) as span:
        span.set_attribute("gen_ai.request.model", MODEL)
        span.set_attribute("gen_ai.operation.name", "chat")
        t0 = time.time()
        resp = http_json("https://openrouter.ai/api/v1/chat/completions",
            {"model": MODEL, "messages": messages, "max_tokens": 2500},
            {"Authorization": f"Bearer {key}"})
        usage = resp.get("usage", {})
        span.set_attribute("gen_ai.usage.input_tokens", usage.get("prompt_tokens", 0))
        span.set_attribute("gen_ai.usage.output_tokens", usage.get("completion_tokens", 0))
        span.set_attribute("gen_ai.usage.total_tokens", usage.get("total_tokens", 0))
        span.set_attribute("gen_ai.response.model", resp.get("model", MODEL))
        span.set_attribute("gen_ai.input.messages",
                           json.dumps([{"role": m["role"], "content": str(m["content"])[:500]} for m in messages])[:4000])
        text = resp["choices"][0]["message"].get("content") or ""
        span.set_attribute("gen_ai.output.messages",
                           json.dumps([{"role": "assistant", "content": text[:1000]}]))
        return text, usage, round(time.time() - t0, 2)


def main():
    ap = argparse.ArgumentParser(); ap.add_argument("--mode", choices=["buggy", "fixed"], required=True)
    mode = ap.parse_args().mode
    sentry_sdk.init(dsn=os.environ.get("SENTRY_DSN") or None, traces_sample_rate=1.0,
                    transport=CurlTransport,
                    environment="challenge", release="gatekeeper-1.0")
    sentry_sdk.set_tag("gatekeeper.mode", mode)
    totals = {"input": 0, "output": 0, "calls": 0}
    trace_id = None
    conv_id = f"gatekeeper-{mode}-{int(time.time())}"
    try:
        from sentry_sdk import ai as sentry_ai
        sentry_ai.set_conversation_id(conv_id)
    except Exception as e:
        print(f"set_conversation_id failed: {e}", file=sys.stderr)
    with sentry_sdk.start_span(name="invoke_agent Gatekeeper", attributes={"sentry.op":"gen_ai.invoke_agent"}) as root:
        root.set_attribute("gen_ai.agent.name", "Gatekeeper")
        trace_id = root.trace_id
        plan, u, dt = chat([{"role": "user", "content":
            "You triage free coding bounties. In 2 sentences, state your plan to pick "
            "one bounty whose paid band is realistic (few submissions per paid place)."}], "plan")
        totals["input"] += u.get("prompt_tokens", 0); totals["output"] += u.get("completion_tokens", 0); totals["calls"] += 1
        listing = run_tool("fetch_competitions", {"mode": mode})
        broken = run_tool("fetch_detail", {"slug": "desk-spec-rego-99999999"})  # bonus: broken tool call
        rank, u, dt2 = chat([{"role": "user", "content":
            "Pick the single best bounty from this data (high pot, low submissions). "
            "Reply with slug, potUsd, submissionCount only.\n" + json.dumps(listing)}], "rank")
        totals["input"] += u.get("prompt_tokens", 0); totals["output"] += u.get("completion_tokens", 0); totals["calls"] += 1
        root.set_attribute("gen_ai.usage.input_tokens", totals["input"])
        root.set_attribute("gen_ai.usage.output_tokens", totals["output"])
        root.set_attribute("gen_ai.usage.total_tokens", totals["input"] + totals["output"])
    sentry_sdk.flush(timeout=60)
    out = {"mode": mode, "model": MODEL, "totals": totals, "plan": plan[:300],
           "pick": rank[:300], "broken_tool": broken, "dsn_set": bool(os.environ.get("SENTRY_DSN")), "trace_id": trace_id, "conversation_id": conv_id, "org": "freelancer-h9", "project": "gatekeeper-agent"}
    print(json.dumps(out, indent=2))
    with open(os.path.join(os.path.dirname(__file__), "..", "runs", f"{mode}.json"), "w") as f:
        json.dump(out, f, indent=2)

if __name__ == "__main__":
    main()
