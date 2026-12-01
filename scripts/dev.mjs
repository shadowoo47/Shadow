import { spawn } from "node:child_process";
import path from "node:path";
import fs from "node:fs";
import { fileURLToPath } from "node:url";

const __filename = fileURLToPath(import.meta.url);
const __dirname = path.dirname(__filename);
const ROOT = path.resolve(__dirname, "..");

// Detect Python executable (virtualenv or system python)
function getPythonCommand() {
  const winVenv = path.join(ROOT, ".venv", "Scripts", "python.exe");
  const unixVenv = path.join(ROOT, ".venv", "bin", "python");

  if (fs.existsSync(winVenv)) return winVenv;
  if (fs.existsSync(unixVenv)) return unixVenv;

  return process.platform === "win32" ? "python" : "python3";
}

const pythonCmd = getPythonCommand();
const npmCmd = process.platform === "win32" ? "npm.cmd" : "npm";

console.log("\x1b[36m%s\x1b[0m", "==========================================================");
console.log("\x1b[36m%s\x1b[0m", "  Launching SHADOW (Unified Dev: Backend + Frontend)       ");
console.log("\x1b[36m%s\x1b[0m", "==========================================================");
console.log(`• Python runtime: ${pythonCmd}`);
console.log(`• Project root:   ${ROOT}`);
console.log(`• Backend port:   7860 (FastAPI / WebRTC / Audio Engine)`);
console.log(`• Frontend port:  8443 (Vite Dashboard -> auto-opening browser)`);
console.log("----------------------------------------------------------\n");

// 1. Spawn Backend (FastAPI / Vocal Synthesis Engine)
// IMPORTANT: the backend MUST run through scripts/serve_backend.py (a guarded
// 'if __name__ == "__main__"' uvicorn entry), NOT 'python -m uvicorn'.
// RealtimeSTT runs its whisper model worker in a spawned child process on
// Windows; a spawned child re-imports the parent __main__ module, and
// 'python -m uvicorn' would make the child start a second server and die.
const backend = spawn(
  pythonCmd,
  [path.join("scripts", "serve_backend.py")],
  {
    cwd: ROOT,
    stdio: ["ignore", "pipe", "pipe"],
    shell: false,
    // Loopback: the Vite dashboard proxies /api and /ws to the backend.
    env: {
      ...process.env,
      PYTHONUNBUFFERED: "1",
      SHADOW_HOST: process.env.SHADOW_HOST || "127.0.0.1",
      SHADOW_PORT: process.env.SHADOW_PORT || "7860",
    },
  }
);

backend.stdout.on("data", (data) => {
  const lines = data.toString().split("\n");
  for (const line of lines) {
    if (line.trim()) {
      console.log(`\x1b[35m[Backend]\x1b[0m ${line}`);
    }
  }
});

backend.stderr.on("data", (data) => {
  const lines = data.toString().split("\n");
  for (const line of lines) {
    if (line.trim()) {
      console.log(`\x1b[31m[Backend:err]\x1b[0m ${line}`);
    }
  }
});

// 2. Spawn Frontend (Vite)
const frontend =
  process.platform === "win32"
    ? spawn("cmd.exe", ["/d", "/s", "/c", "npm --prefix Frontend run dev"], {
        cwd: ROOT,
        stdio: ["ignore", "pipe", "pipe"],
        shell: false,
        env: process.env,
      })
    : spawn(
        npmCmd,
        ["--prefix", "Frontend", "run", "dev"],
        {
          cwd: ROOT,
          stdio: ["ignore", "pipe", "pipe"],
          shell: false,
          env: process.env,
        }
      );

frontend.stdout.on("data", (data) => {
  const lines = data.toString().split("\n");
  for (const line of lines) {
    if (line.trim()) {
      console.log(`\x1b[36m[Frontend]\x1b[0m ${line}`);
    }
  }
});

frontend.stderr.on("data", (data) => {
  const lines = data.toString().split("\n");
  for (const line of lines) {
    if (line.trim()) {
      console.log(`\x1b[33m[Frontend:warn]\x1b[0m ${line}`);
    }
  }
});

function cleanup() {
  console.log("\n\x1b[33m%s\x1b[0m", "Shutting down SHADOW servers...");
  try {
    backend.kill("SIGTERM");
  } catch {}
  try {
    frontend.kill("SIGTERM");
  } catch {}
  process.exit(0);
}

process.on("SIGINT", cleanup);
process.on("SIGTERM", cleanup);
process.on("exit", cleanup);

backend.on("exit", (code) => {
  if (code !== 0 && code !== null) {
    console.error(`\x1b[31mBackend exited with code ${code}\x1b[0m`);
  }
});

frontend.on("exit", (code) => {
  if (code !== 0 && code !== null) {
    console.error(`\x1b[31mFrontend exited with code ${code}\x1b[0m`);
  }
});
