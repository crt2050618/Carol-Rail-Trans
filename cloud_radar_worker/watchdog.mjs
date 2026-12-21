// Public requests can only read status. Only the scheduled handler can dispatch.
export const WATCH_CRON = "5,15,25,35,45,55 * * * *";
const runs = "https://api.github.com/repos/crt2050618/Carol-Rail-Trans/actions/workflows/cloud_collect.yml";
const health = "https://crt2050618.github.io/Carol-Rail-Trans/data/health.json";
const minute = 60000;

export async function checkRadar(env, now = Date.now()) {
  const report = {checked: new Date(now).toISOString(), last: null, state: "checking"};
  async function finish(state) {
    report.state = state;
    await env.RADAR.put("watchdog", JSON.stringify(report), {expirationTtl: 86400});
    return report;
  }
  try {
    const response = await fetch(health + "?slot=" + Math.floor(now / (10 * minute)),
                                 {signal: AbortSignal.timeout(10000)});
    if (response.ok) {
      const last = Date.parse((await response.json()).last_run_bjt);
      if (Number.isFinite(last) && last <= now) report.last = new Date(last).toISOString();
    }
  } catch { /* A Pages outage must not disable dispatch. */ }
  if (!env.GITHUB_DISPATCH_TOKEN) return finish("authorization_required");
  if (report.last && now - Date.parse(report.last) < 8 * minute) return finish("fresh");
  if (!/^[!-~]+$/.test(env.GITHUB_DISPATCH_TOKEN.trim())) return finish("invalid_token_format");
  const headers = {
    "Accept": "application/vnd.github+json",
    "User-Agent": "AeroPattern-collector-watchdog",
    "Authorization": "Bearer " + env.GITHUB_DISPATCH_TOKEN.trim(),
    "X-GitHub-Api-Version": "2026-03-10",
  };
  let phase = "list";
  try {
    const latest = await fetch(runs + "/runs?branch=main&per_page=5", {
      headers, redirect: "manual", signal: AbortSignal.timeout(10000),
    });
    if (!latest.ok) return finish("github_" + latest.status);
    const active = (await latest.json()).workflow_runs.some(run =>
      run.event !== "workflow_run" && run.status !== "completed" &&
      now - Date.parse(run.created_at) < 12 * minute);
    if (active) return finish("in_progress");
    phase = "dispatch";
    const result = await fetch(runs + "/dispatches", {
      method: "POST", headers, body: JSON.stringify({ref: "main"}),
      redirect: "manual", signal: AbortSignal.timeout(10000),
    });
    return finish(result.ok ? "dispatched" : "github_" + result.status);
  } catch (error) {
    report.phase = phase;
    report.reason = error.name === "TimeoutError" ? "timeout" : "request_failed";
    return finish("github_unreachable");
  }
}
