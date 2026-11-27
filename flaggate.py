"""Review and recheck scoped Flagsmith environment defaults before a release."""
import argparse
from concurrent.futures import ThreadPoolExecutor
import hashlib
import json
import os
from pathlib import Path
import sys
import time
from urllib.error import HTTPError, URLError
from urllib.parse import urlsplit
from urllib.request import HTTPRedirectHandler, Request, build_opener


API = "https://edge.api.flagsmith.com/api/v1/flags/"
MAX_BODY = 4 * 1024 * 1024
MAX_APPROVAL_AGE = 30 * 60


class GateError(Exception):
    pass


class RejectRedirect(HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


def canonical(data):
    return json.dumps(data, sort_keys=True, separators=(",", ":"), allow_nan=False)


def digest(data):
    return hashlib.sha256(canonical(data).encode()).hexdigest()


def no_duplicate_keys(pairs):
    result = {}
    for key, value in pairs:
        if key in result:
            raise ValueError("duplicate object member")
        result[key] = value
    return result


def decode(raw):
    try:
        data = json.loads(raw, object_pairs_hook=no_duplicate_keys)
        canonical(data)
    except (ValueError, RecursionError) as exc:
        raise GateError("Invalid JSON response or artifact") from exc
    return data


def flags_index(rows):
    if not isinstance(rows, list):
        raise GateError("Expected a Flagsmith flag list")
    result = {}
    for row in rows:
        if not isinstance(row, dict) or not isinstance(row.get("feature"), dict):
            raise GateError("A flag entry is missing its feature")
        name = row["feature"].get("name")
        if not isinstance(name, str) or not name or name in result:
            raise GateError("Expected unique, nonempty feature names")
        if type(row.get("enabled")) is not bool or "feature_state_value" not in row:
            raise GateError("A flag entry has no valid state or value")
        result[name] = {
            "enabled": row["enabled"],
            "value_sha256": digest(row["feature_state_value"]),
        }
    return result


def read_flags(endpoint, key):
    parts = urlsplit(endpoint)
    local = parts.hostname in {"localhost", "127.0.0.1", "::1"}
    if parts.scheme not in ({"http", "https"} if local else {"https"}):
        raise GateError("Use HTTPS or a loopback HTTP endpoint")
    if not parts.hostname or parts.username or parts.password or parts.query or parts.fragment:
        raise GateError("Use a clean Flags API endpoint URL")
    request = Request(endpoint, headers={
        "X-Environment-Key": key,
        "Accept": "application/json",
        "Cache-Control": "no-cache",
    })
    try:
        with build_opener(RejectRedirect).open(request, timeout=8) as response:
            raw = response.read(MAX_BODY + 1)
    except HTTPError as exc:
        raise GateError(f"Flagsmith returned HTTP {exc.code}") from exc
    except (URLError, OSError, ValueError) as exc:
        raise GateError("Could not read the Flagsmith endpoint") from exc
    if len(raw) > MAX_BODY:
        raise GateError("Flagsmith response exceeded the size limit")
    return flags_index(decode(raw))


def env_key(variable):
    key = os.environ.get(variable, "").strip()
    if not key:
        raise GateError(f"Set {variable} to a Flagsmith environment key")
    return key


def current_plan(endpoint, names):
    candidate = env_key("FLAGGATE_STAGING_KEY")
    baseline = env_key("FLAGGATE_PRODUCTION_KEY")
    if candidate == baseline:
        raise GateError("Use two different environment keys")
    with ThreadPoolExecutor(max_workers=2) as pool:
        staging_job = pool.submit(read_flags, endpoint, candidate)
        production_job = pool.submit(read_flags, endpoint, baseline)
        staging, production = staging_job.result(), production_job.result()

    items = []
    for name in sorted(set(names)):
        candidate_state = staging.get(name)
        baseline_state = production.get(name)
        if candidate_state is None or baseline_state is None:
            status = "missing"
        elif candidate_state == baseline_state:
            status = "match"
        elif candidate_state["enabled"] != baseline_state["enabled"]:
            status = "toggle"
        else:
            status = "value"
        items.append({
            "flag": name,
            "status": status,
            "staging": candidate_state,
            "production": baseline_state,
        })

    return {
        "version": 1,
        "scope_sha256": digest([endpoint, candidate, baseline]),
        "items": items,
    }


def show(plan):
    print(f"{'FLAG':32} {'STAGING':8} {'PROD':8}  RESULT")
    for row in plan["items"]:
        display_states = {True: "on", False: "off"}
        left = display_states[row["staging"]["enabled"]] if row["staging"] else "-"
        right = display_states[row["production"]["enabled"]] if row["production"] else "-"
        print(f"{row['flag']:32} {left:8} {right:8}  {row['status']}")
    print(f"Plan: {digest(plan)[:12]}")


def save_new(path, value):
    fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    with os.fdopen(fd, "w", encoding="utf-8") as output:
        output.write(canonical(value) + "\n")


def load(path):
    with Path(path).open("rb") as source:
        content = source.read(MAX_BODY + 1)
    if len(content) > MAX_BODY:
        raise GateError("Artifact exceeded the size limit")
    return decode(content)


def check_plan(plan):
    if not isinstance(plan, dict) or plan.get("version") != 1:
        raise GateError("Unsupported plan format")
    if not isinstance(plan.get("scope_sha256"), str):
        raise GateError("The plan is missing its environment scope")
    items = plan.get("items")
    if not isinstance(items, list) or not items:
        raise GateError("The plan has no flag scope")
    for item in items:
        if not isinstance(item, dict) or not isinstance(item.get("flag"), str):
            raise GateError("Invalid flag scope")
        if item.get("status") not in {"match", "value", "toggle", "missing"}:
            raise GateError("Invalid flag status")
        for lane in ("staging", "production"):
            state = item.get(lane)
            if state is None and item["status"] == "missing":
                continue
            if not isinstance(state, dict) or type(state.get("enabled")) is not bool:
                raise GateError("Invalid flag state")
    if any(item["status"] == "missing" for item in items):
        raise GateError("At least one scoped flag is missing. Resolve it and make a new plan.")
    return items


def verify(plan, approval, fresh, now):
    check_plan(plan)
    if not isinstance(approval, dict) or approval.get("plan_sha256") != digest(plan):
        raise GateError("Approval does not match this plan")
    approved_at = approval.get("approved_at")
    if type(approved_at) is not int or not 0 <= now - approved_at <= MAX_APPROVAL_AGE:
        raise GateError("Approval expired or the approval time is invalid")
    if fresh != plan:
        raise GateError("Flagsmith state or environment scope changed after review")


def cli():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--endpoint", default=API)
    actions = parser.add_subparsers(dest="command", required=True)

    actions.add_parser("inspect", help="Read one environment using FLAGGATE_STAGING_KEY")

    plan = actions.add_parser("plan", help="Fetch both environments and write a review artifact")
    plan.add_argument("--flag", action="append", required=True)
    plan.add_argument("--out", required=True)

    approve = actions.add_parser("approve", help="Record approval by entering the displayed challenge")
    approve.add_argument("plan")
    approve.add_argument("--out", required=True)

    guard = actions.add_parser("verify", help="Re-read the scoped flags before proceeding")
    guard.add_argument("plan")
    guard.add_argument("approval")
    args = parser.parse_args()

    try:
        if args.command == "inspect":
            flags = read_flags(args.endpoint, env_key("FLAGGATE_STAGING_KEY"))
            print(f"Flagsmith returned {len(flags)} environment-default flags.")
            return 0
        if args.command == "plan":
            report = current_plan(args.endpoint, args.flag)
            save_new(args.out, report)
            show(report)
            return 0

        report = load(args.plan)
        items = check_plan(report)
        if args.command == "approve":
            show(report)
            challenge = f"approve {digest(report)[:12]}"
            if not sys.stdin.isatty():
                raise GateError("Approval requires an interactive terminal")
            if input(f'Type "{challenge}" to approve this snapshot: ').strip() != challenge:
                raise GateError("Approval cancelled")
            save_new(args.out, {"plan_sha256": digest(report), "approved_at": int(time.time())})
            print("Approval recorded locally.")
            return 0

        approval = load(args.approval)
        fresh = current_plan(args.endpoint, [item["flag"] for item in items])
        verify(report, approval, fresh, int(time.time()))
        print("PASS · Current Flagsmith defaults match the approved snapshot.")
        return 0
    except (GateError, OSError, EOFError, ValueError, RecursionError) as exc:
        print(f"BLOCK · {exc}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(cli())
