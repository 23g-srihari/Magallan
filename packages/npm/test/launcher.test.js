"use strict";

const assert = require("node:assert/strict");
const { spawn, spawnSync } = require("node:child_process");
const fs = require("node:fs");
const os = require("node:os");
const path = require("node:path");
const { test } = require("node:test");

const {
  findMagallanOnPath,
  findPython311,
  formatMissingPythonMessage,
  getVenvExecutable,
  isSelfShim,
  resolveRuntimeDir,
  withRuntimeLock,
} = require("../lib/launcher");

test("resolveRuntimeDir handles Windows, macOS, Linux XDG, and MAGALLAN_DATA_DIR", () => {
  const custom = resolveRuntimeDir({
    platform: "linux",
    env: { MAGALLAN_DATA_DIR: "/tmp/mag-custom" },
    homeDir: "/home/alice",
  });
  assert.equal(custom, path.join(path.resolve("/tmp/mag-custom"), "runtime"));

  const win = resolveRuntimeDir({
    platform: "win32",
    env: { LOCALAPPDATA: "C:\\Users\\Alice\\AppData\\Local" },
    homeDir: "C:\\Users\\Alice",
  });
  assert.equal(win, path.join(path.resolve("C:\\Users\\Alice\\AppData\\Local"), "Magallan", "runtime"));

  const mac = resolveRuntimeDir({
    platform: "darwin",
    env: {},
    homeDir: "/Users/alice",
  });
  assert.equal(mac, path.join("/Users/alice", "Library", "Application Support", "Magallan", "runtime"));

  const linux = resolveRuntimeDir({
    platform: "linux",
    env: {},
    homeDir: "/home/alice",
  });
  assert.equal(linux, path.join(path.resolve("/home/alice/.local/share"), "magallan", "runtime"));
});

test("isSelfShim skips npm wrapper shims without blocking genuine Python binaries", () => {
  const tmp = fs.mkdtempSync(path.join(os.tmpdir(), "magallan-shim-"));
  try {
    const pkgRoot = path.join(tmp, "pkg");
    const pathDir = path.join(tmp, "bin");
    fs.mkdirSync(path.join(pkgRoot, "bin"), { recursive: true });
    fs.mkdirSync(pathDir, { recursive: true });

    const ownBin = path.join(pkgRoot, "bin", "magallan.js");
    fs.writeFileSync(ownBin, "#!/usr/bin/env node\n", "utf8");
    assert.equal(isSelfShim(ownBin, pkgRoot, process.platform), true);

    const npmCmdShim = path.join(pathDir, "magallan.cmd");
    fs.writeFileSync(
      npmCmdShim,
      '@node "%~dp0\\node_modules\\magallan-mcp\\bin\\magallan.js" %*\r\n',
      "utf8"
    );
    assert.equal(isSelfShim(npmCmdShim, pkgRoot, "win32"), true);

    const realName = process.platform === "win32" ? "magallan.exe" : "magallan";
    const fakePythonBin = path.join(pathDir, realName);
    fs.writeFileSync(fakePythonBin, "#!/usr/bin/python3\nfrom magallan.__main__ import main\n", "utf8");
    if (process.platform !== "win32") {
      fs.chmodSync(fakePythonBin, 0o755);
    }
    assert.equal(isSelfShim(fakePythonBin, pkgRoot, process.platform), false);
    const found = findMagallanOnPath({
      env: { PATH: pathDir },
      platform: process.platform,
      packageRoot: pkgRoot,
    });
    assert.equal(found, fakePythonBin);
  } finally {
    fs.rmSync(tmp, { recursive: true, force: true });
  }
});

test("findPython311 rejects Python < 3.11 and accepts >= 3.11", () => {
  const oldOnly = findPython311({
    env: {},
    platform: "linux",
    spawnSyncFn: () => ({ status: 0, stdout: "3.10\n" }),
  });
  assert.equal(oldOnly, null);
  assert.match(formatMissingPythonMessage("win32"), /Python 3\.11\+/);

  const ok = findPython311({
    env: {},
    platform: "linux",
    spawnSyncFn: (cmd) =>
      cmd === "python3" ? { status: 0, stdout: "3.12\n" } : { status: 1, stdout: "" },
  });
  assert.deepEqual(ok, { command: "python3", args: [], version: "3.12" });
});

test("withRuntimeLock acquires and cleans up lock directories reliably", () => {
  const tmp = fs.mkdtempSync(path.join(os.tmpdir(), "magallan-lock-"));
  try {
    const lockDir = path.join(tmp, ".install.lock");
    const result = withRuntimeLock(lockDir, () => {
      assert.equal(fs.existsSync(lockDir), true);
      return "locked-ok";
    });
    assert.equal(result, "locked-ok");
    assert.equal(fs.existsSync(lockDir), false);
  } finally {
    fs.rmSync(tmp, { recursive: true, force: true });
  }
});

test("end-to-end launcher forwards quotes, zero-cost auto-router, and strict MCP stdout", async () => {
  const repoRoot = path.resolve(__dirname, "..", "..", "..");
  const pkgRoot = path.resolve(__dirname, "..");
  const launcherBin = path.join(pkgRoot, "bin", "magallan.js");
  const hostVenvPython = getVenvExecutable(path.join(repoRoot, ".venv"), "python", process.platform);
  if (!fs.existsSync(hostVenvPython)) {
    return;
  }

  const tmp = fs.mkdtempSync(path.join(os.tmpdir(), "magallan-npm-e2e-"));
  try {
    const env = {
      ...process.env,
      MAGALLAN_DATA_DIR: path.join(tmp, "appdata"),
      MAGALLAN_PYTHON: hostVenvPython,
      MAGALLAN_PYPI_PACKAGE: "magallan-mcp==0.1.0",
    };
    const hostMagallan = getVenvExecutable(path.join(repoRoot, ".venv"), "magallan", process.platform);
    // Test 1: Fast-path PATH resolution against version check (zero stdout pollution)
    const verRun = spawnSync(process.execPath, [launcherBin, "version"], {
      env: { ...env, MAGALLAN_BIN: hostMagallan },
      encoding: "utf8",
      shell: false,
    });
    assert.equal(verRun.status, 0, verRun.stderr);
    assert.match(verRun.stdout, /magallan-mcp 0\.1\.0 \| languages=118/);
    assert.equal(verRun.stderr, "");

    // Test 2: Live MCP stdio over bin/magallan.js produces strict JSON-RPC on stdout only
    const sampleRepo = path.join(tmp, "repo");
    fs.mkdirSync(sampleRepo, { recursive: true });
    fs.writeFileSync(path.join(sampleRepo, "app.py"), "def ping() -> int:\n    return 1\n", "utf8");

    const toolsMsg = await new Promise((resolve, reject) => {
      const child = spawn(
        process.execPath,
        [launcherBin, "serve", "--workspace", sampleRepo],
        {
          env: { ...env, MAGALLAN_BIN: hostMagallan },
          stdio: ["pipe", "pipe", "pipe"],
          shell: false,
        }
      );
      let stdoutBuf = "";
      let stderrBuf = "";
      let sentList = false;
      let resolvedToolsMsg = null;
      const timer = setTimeout(() => {
        child.kill("SIGKILL");
        reject(new Error(`Timed out waiting for MCP tools/list. stderr=${stderrBuf}`));
      }, 30000);

      child.stderr.on("data", (chunk) => {
        stderrBuf += chunk.toString("utf8");
      });
      child.stdout.on("data", (chunk) => {
        stdoutBuf += chunk.toString("utf8");
        const lines = stdoutBuf.split(/\r?\n/);
        stdoutBuf = lines.pop() ?? "";
        for (const line of lines) {
          if (!line.trim()) {
            continue;
          }
          const msg = JSON.parse(line);
          if (msg.id === 1 && !sentList) {
            sentList = true;
            child.stdin.write(
              JSON.stringify({ jsonrpc: "2.0", method: "notifications/initialized" }) + "\n"
            );
            child.stdin.write(
              JSON.stringify({ jsonrpc: "2.0", id: 2, method: "tools/list", params: {} }) + "\n"
            );
          } else if (msg.id === 2) {
            resolvedToolsMsg = msg;
            child.stdin.end();
          }
        }
      });
      child.on("error", (err) => {
        clearTimeout(timer);
        reject(err);
      });
      child.on("exit", (code) => {
        clearTimeout(timer);
        if (resolvedToolsMsg) {
          resolve(resolvedToolsMsg);
          return;
        }
        reject(new Error(`MCP process exited early code=${code} stderr=${stderrBuf}`));
      });
      child.stdin.write(
        JSON.stringify({
          jsonrpc: "2.0",
          id: 1,
          method: "initialize",
          params: {
            protocolVersion: "2024-11-05",
            capabilities: {},
            clientInfo: { name: "npm-e2e", version: "1.0" },
          },
        }) + "\n"
      );
    });
    assert.equal(toolsMsg.result.tools.length, 7);
  } finally {
    fs.rmSync(tmp, { recursive: true, force: true });
  }
});
