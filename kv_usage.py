"""Local, opt-in Cloudflare account KV usage. Never publish account details."""
import json
import os
import subprocess
from datetime import datetime, timezone
from pathlib import Path

import httpx


def summarize(groups, now):
    totals = {"read": 0, "write": 0}
    for group in groups:
        action = group["dimensions"]["actionType"]
        if action in totals:
            totals[action] += group["sum"]["requests"]
    return dict(**totals, checked=now.astimezone().isoformat(timespec="seconds"),
                warning=totals["read"] >= 70000 or totals["write"] >= 700)


def usage(home):
    import tomllib
    if not (home / "kv_monitor").exists():
        return None
    now = datetime.now(timezone.utc)
    cache = home / "kv_usage.json"
    if cache.exists():
        last = json.loads(cache.read_bytes())
        checked = datetime.fromisoformat(last["checked"]).astimezone(timezone.utc)
        if checked.date() == now.date() and 0 <= (now - checked).total_seconds() < 1800:
            return last
    # Let the installed CLI handle OAuth expiry. No downloads or interactive login.
    config = Path(os.environ["APPDATA"]) / "xdg.config/.wrangler/config/default.toml"
    if not config.exists():
        return None
    subprocess.run(["npx.cmd", "--offline", "--yes", "wrangler", "whoami"],
                   cwd=home, stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                   stderr=subprocess.DEVNULL, timeout=20, check=True,
                   creationflags=subprocess.CREATE_NO_WINDOW)
    auth = tomllib.loads(config.read_text(encoding="utf-8"))
    with httpx.Client(base_url="https://api.cloudflare.com/client/v4/", timeout=8,
                      headers={"Authorization": "Bearer " + auth["oauth_token"]}) as client:
        account, = client.get("accounts").raise_for_status().json()["result"]
        query = """query($account:String!, $start:Time!) {
          viewer { accounts(filter:{accountTag:$account}) {
            kvOperationsAdaptiveGroups(limit:30,filter:{datetime_geq:$start}) {
              sum {requests} dimensions {actionType}
            }
          }}
        }"""
        variables = {"account": account["id"], "start": now.strftime("%Y-%m-%dT00:00:00Z")}
        response = client.post("graphql", json=dict(query=query, variables=variables)).raise_for_status().json()
        if response.get("errors"):
            raise ValueError("KV analytics unavailable")
        result = summarize(response["data"]["viewer"]["accounts"][0]["kvOperationsAdaptiveGroups"], now)
    cache.write_text(json.dumps(result), encoding="utf-8")
    return result
