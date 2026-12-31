import { spawn, execFileSync, type ChildProcess } from "node:child_process";
import { closeSync, mkdtempSync, openSync, readFileSync, rmSync } from "node:fs";
import { tmpdir } from "node:os";
import path from "node:path";

const REPO = path.resolve(__dirname, "..", "..");
const WEB = path.resolve(__dirname, "..");
const PYTHON = path.join(REPO, ".venv", "bin", "python");
const UVICORN = path.join(REPO, ".venv", "bin", "uvicorn");
const API = "http://127.0.0.1:8765";
const SITE = "http://127.0.0.1:3765";

async function waitFor(url: string, ok: (status: number) => boolean, what: string, ms = 120_000) {
  const deadline = Date.now() + ms;
  while (Date.now() < deadline) {
    try {
      const res = await fetch(url, { redirect: "manual" });
      if (ok(res.status)) return;
    } catch {
      // not up yet
    }
    await new Promise((r) => setTimeout(r, 500));
  }
  throw new Error(`${what} did not become ready at ${url}`);
}

function kill(child: ChildProcess) {
  if (child.pid === undefined) return;
  try {
    process.kill(-child.pid, "SIGTERM"); // the whole process group (next dev forks workers)
  } catch {
    // already gone
  }
}

const MISSING_URL = "DATABASE_URL is not set: start Postgres with 'docker compose up -d db'";

/** The server URL with its database name replaced (the e2e suite owns `audit_e2e`). */
function e2eDatabaseUrl(base: string): string {
  const url = new URL(base);
  url.pathname = "/audit_e2e";
  return url.toString();
}

/** Builds data in a temp dir, starts both servers, returns the teardown. */
export default async function globalSetup() {
  if (!process.env.DATABASE_URL) throw new Error(MISSING_URL);
  const databaseUrl = e2eDatabaseUrl(process.env.DATABASE_URL);
  for (const url of [`${API}/me`, `${SITE}/`]) {
    const up = await fetch(url, { redirect: "manual" }).then(() => true, () => false);
    if (up) throw new Error(`${url} already answers; stop the other server before running e2e`);
  }
  const dir = mkdtempSync(path.join(tmpdir(), "workbench-e2e-"));
  const env = { ...process.env, PYTHONPATH: REPO };
  const py = (...args: string[]) => execFileSync(PYTHON, args, { cwd: dir, env, stdio: "inherit" });
  py("-m", "scripts.synth", "--out", "out/synth", "--docs-out", "out/docs");
  py("-m", "detection.run", "--input", "out/synth", "--out", "out/runs");
  py("-m", "scripts.dev_tokens", "--out", "out/dev");
  // Fresh database for every run (db.reset creates audit_e2e if absent; dev only).
  execFileSync(PYTHON, ["-m", "db.reset", "--url", databaseUrl], {
    cwd: dir, env: { ...env, APP_ENV: "dev" }, stdio: "inherit",
  });

  const read = (f: string) => readFileSync(path.join(dir, "out", "dev", f), "utf8");
  const children: ChildProcess[] = [];
  const start = (name: string, cmd: string, args: string[], cwd: string, extra: Record<string, string>) => {
    const log = openSync(path.join(dir, `${name}.log`), "a");
    const child = spawn(cmd, args, { cwd, env: { ...env, ...extra }, detached: true, stdio: ["ignore", log, log] });
    closeSync(log);
    children.push(child);
  };

  start("api", UVICORN, ["api.main:dev_app", "--factory", "--host", "127.0.0.1", "--port", "8765", "--workers", "2"], dir, {
    APP_ENV: "dev",
    DATABASE_URL: databaseUrl,
    DEV_INPUT_DIR: path.join(dir, "out", "synth"),
    DEV_DOCS_DIR: path.join(dir, "out", "docs"),
    DEV_JWT_PUBLIC_KEY: read("dev_public.txt"),
    DEV_USERS: read("users.json"),
  });
  // The dossier job worker: the scripted model and in-process tools, so no model or MCP servers.
  start("worker", PYTHON, ["-m", "agents.worker", "--url", databaseUrl], dir, {
    APP_ENV: "dev",
    MODEL_PROVIDER: "scripted",
    AGENT_TOOLS: "inprocess",
    AGENT_WORKERS: "1",
    // Required by the worker (it runs the full audit-chain scan); unset, it exits at start.
    // Not set on the API, which would otherwise run the scan in each of its workers too.
    AUDIT_FULL_VERIFY_SECONDS: "300",
  });
  // E2E_WEB=start serves an existing `next build` (production CSP) instead of `next dev`.
  const webCmd = process.env.E2E_WEB === "start" ? "start" : "dev";
  start("web", "npx", ["next", webCmd, "-p", "3765"], WEB, {
    APP_ENV: "dev",
    API_BASE_URL: API,
    DEV_TOKENS: read("tokens.json"),
  });

  const teardown = async () => {
    children.forEach(kill);
    rmSync(dir, { recursive: true, force: true });
  };
  try {
    await waitFor(`${API}/me`, (s) => s === 401, "API");
    await waitFor(`${SITE}/`, (s) => s === 200, "web app");
  } catch (e) {
    for (const name of ["api", "worker", "web"]) {
      const tail = readFileSync(path.join(dir, `${name}.log`), "utf8").split("\n").slice(-30).join("\n");
      console.error(`--- ${name} log (tail) ---\n${tail}`);
    }
    await teardown();
    throw e;
  }
  return teardown;
}
