"use strict";

const path = require("node:path");
const { spawn, spawnSync } = require("node:child_process");

function buildSpawnArgs(cmdSpec, args, platform = process.platform) {
  const fullArgs = [...(cmdSpec.baseArgs || []), ...args];
  const ext = path.extname(cmdSpec.command).toLowerCase();
  if (platform === "win32" && (ext === ".cmd" || ext === ".bat")) {
    return {
      command: process.env.ComSpec || "cmd.exe",
      args: ["/d", "/s", "/c", cmdSpec.command, ...fullArgs],
    };
  }
  return { command: cmdSpec.command, args: fullArgs };
}

function runTextCommand(cmdSpec, args, options = {}) {
  const cwd = options.cwd || process.cwd();
  const env = options.env || process.env;
  const timeoutMs = options.timeoutMs || 600000;
  const onOutput = typeof options.onOutput === "function" ? options.onOutput : null;
  const cancellationToken = options.cancellationToken || null;
  const invoked = buildSpawnArgs(cmdSpec, args);
  return new Promise((resolve) => {
    const child = spawn(invoked.command, invoked.args, {
      cwd,
      env,
      shell: false,
      stdio: ["ignore", "pipe", "pipe"],
    });
    let stdout = "";
    let stderr = "";
    let settled = false;
    let cancelSub = null;
    if (cancellationToken && typeof cancellationToken.onCancellationRequested === "function") {
      cancelSub = cancellationToken.onCancellationRequested(() => {
        killProcessTree(child);
      });
    }
    const finish = (result) => {
      if (settled) {
        return;
      }
      settled = true;
      clearTimeout(timer);
      if (cancelSub && typeof cancelSub.dispose === "function") {
        cancelSub.dispose();
      }
      resolve(result);
    };
    const timer = setTimeout(() => {
      killProcessTree(child);
      finish({ exitCode: 124, stdout, stderr: `${stderr}\nCommand timed out.` });
    }, timeoutMs);

    child.stdout.on("data", (chunk) => {
      const text = chunk.toString("utf8");
      stdout += text;
      if (onOutput) {
        onOutput(text);
      }
    });
    child.stderr.on("data", (chunk) => {
      const text = chunk.toString("utf8");
      stderr += text;
      if (onOutput) {
        onOutput(text);
      }
    });
    child.on("error", (err) => {
      finish({ exitCode: 1, stdout, stderr: err.message });
    });
    child.on("exit", (code) => {
      finish({ exitCode: typeof code === "number" ? code : 1, stdout, stderr });
    });
  });
}

async function runJsonCommand(cmdSpec, args, options = {}) {
  const result = await runTextCommand(cmdSpec, args, options);
  let parsed = null;
  const trimmed = result.stdout.trim();
  if (trimmed) {
    try {
      parsed = JSON.parse(trimmed);
    } catch {
      parsed = null;
    }
  }
  return {
    exitCode: result.exitCode,
    data: parsed,
    stdout: result.stdout,
    stderr: result.stderr,
  };
}

function killProcessTree(child, platform = process.platform) {
  if (!child || child.exitCode !== null) {
    return;
  }
  if (platform === "win32" && child.pid) {
    spawnSync("taskkill", ["/pid", String(child.pid), "/t", "/f"], {
      stdio: "ignore",
      shell: false,
    });
    return;
  }
  try {
    child.kill("SIGINT");
  } catch {
    // Process already exited.
  }
}

class WatchManager {
  constructor({ onStateChange, output } = {}) {
    this._watchers = new Map();
    this._onStateChange = onStateChange || (() => {});
    this._output = output || null;
  }

  isWatching(workspaceRoot) {
    const proc = this._watchers.get(workspaceRoot);
    return Boolean(proc && proc.exitCode === null);
  }

  start(cmdSpec, workspaceRoot, options = {}) {
    if (this.isWatching(workspaceRoot)) {
      return false;
    }
    const args = ["watch", "--workspace", workspaceRoot];
    if (options.mode) {
      args.push("--mode", options.mode);
    }
    if (options.useLocal) {
      args.push("--local");
    }
    const invoked = buildSpawnArgs(cmdSpec, args);
    const child = spawn(invoked.command, invoked.args, {
      cwd: workspaceRoot,
      shell: false,
      stdio: ["ignore", "pipe", "pipe"],
    });
    this._watchers.set(workspaceRoot, child);
    const log = (chunk) => {
      if (this._output) {
        this._output.append(chunk.toString("utf8"));
      }
    };
    child.stdout.on("data", log);
    child.stderr.on("data", log);
    child.on("exit", (code) => {
      if (this._watchers.get(workspaceRoot) === child) {
        this._watchers.delete(workspaceRoot);
        if (this._output) {
          this._output.appendLine(`[magallan] Watch stopped (${workspaceRoot}, exit=${code}).`);
        }
        this._onStateChange(workspaceRoot, false);
      }
    });
    this._onStateChange(workspaceRoot, true);
    return true;
  }

  stop(workspaceRoot) {
    const child = this._watchers.get(workspaceRoot);
    if (!child) {
      return false;
    }
    this._watchers.delete(workspaceRoot);
    killProcessTree(child);
    this._onStateChange(workspaceRoot, false);
    return true;
  }

  stopAll() {
    for (const root of Array.from(this._watchers.keys())) {
      this.stop(root);
    }
  }
}

module.exports = {
  WatchManager,
  buildSpawnArgs,
  killProcessTree,
  runJsonCommand,
  runTextCommand,
};
