"use strict";

const fs = require("node:fs");
const os = require("node:os");
const path = require("node:path");
const { spawn, spawnSync } = require("node:child_process");

const MIN_PYTHON_MINOR = 11;

function resolveAppDataBase(options = {}) {
  const platform = options.platform || process.platform;
  const env = options.env || process.env;
  const homeDir = options.homeDir || os.homedir();
  const custom = (env.MAGALLAN_DATA_DIR || "").trim();
  if (custom) {
    return path.resolve(custom);
  }
  if (platform === "win32") {
    const localAppData = (env.LOCALAPPDATA || "").trim();
    const base = localAppData || path.join(homeDir, "AppData", "Local");
    return path.join(path.resolve(base), "Magallan");
  }
  if (platform === "darwin") {
    return path.join(homeDir, "Library", "Application Support", "Magallan");
  }
  const xdg = (env.XDG_DATA_HOME || "").trim();
  const base = xdg || path.join(homeDir, ".local", "share");
  return path.join(path.resolve(base), "magallan");
}

function resolveRuntimeDir(options = {}) {
  return path.join(resolveAppDataBase(options), "runtime");
}

function getVenvExecutable(venvDir, name, platform = process.platform) {
  return platform === "win32"
    ? path.join(venvDir, "Scripts", `${name}.exe`)
    : path.join(venvDir, "bin", name);
}

function isFile(filePath) {
  try {
    return fs.statSync(filePath).isFile();
  } catch {
    return false;
  }
}

function findOnPath(names, options = {}) {
  const env = options.env || process.env;
  const rawPath = env.PATH || env.Path || "";
  if (!rawPath) {
    return null;
  }
  for (const dirEntry of rawPath.split(path.delimiter)) {
    const dir = dirEntry.trim().replace(/^"|"$/g, "");
    if (!dir) {
      continue;
    }
    for (const exeName of names) {
      const candidate = path.join(dir, exeName);
      if (isFile(candidate)) {
        return candidate;
      }
    }
  }
  return null;
}

function resolveCliCommand(options = {}) {
  const platform = options.platform || process.platform;
  const env = options.env || process.env;
  const homeDir = options.homeDir || os.homedir();
  const configured = (options.configuredPath || "").trim();

  if (configured && isFile(configured)) {
    return { command: configured, baseArgs: [], source: "setting", needsBootstrap: false };
  }
  const directNames = platform === "win32" ? ["magallan.exe"] : ["magallan"];
  const onPath = findOnPath(directNames, { env });
  if (onPath) {
    return { command: onPath, baseArgs: [], source: "path", needsBootstrap: false };
  }

  const runtimeDir = resolveRuntimeDir({ platform, env, homeDir });
  const managedExe = getVenvExecutable(path.join(runtimeDir, "venv"), "magallan", platform);
  if (isFile(managedExe)) {
    return { command: managedExe, baseArgs: [], source: "managed", needsBootstrap: false };
  }

  const customBin = (env.MAGALLAN_BIN || "").trim();
  if (customBin && isFile(customBin)) {
    return { command: customBin, baseArgs: [], source: "env", needsBootstrap: false };
  }

  if (platform === "win32") {
    const cmdShim = findOnPath(["magallan.cmd"], { env });
    if (cmdShim) {
      return { command: cmdShim, baseArgs: [], source: "npm-shim", needsBootstrap: true };
    }
  }
  return null;
}

function findPython311(options = {}) {
  const env = options.env || process.env;
  const platform = options.platform || process.platform;
  const spawnSyncFn = options.spawnSyncFn || spawnSync;
  const candidates =
    platform === "win32"
      ? [
          ["python", []],
          ["python3", []],
          ["py", ["-3"]],
        ]
      : [
          ["python3", []],
          ["python", []],
        ];
  const probe = "import sys; print(f'{sys.version_info[0]}.{sys.version_info[1]}')";
  for (const [cmd, prefix] of candidates) {
    const res = spawnSyncFn(cmd, [...prefix, "-c", probe], {
      env,
      encoding: "utf8",
      shell: false,
      timeout: 8000,
    });
    if (res.status !== 0 || !res.stdout) {
      continue;
    }
    const match = String(res.stdout).trim().match(/^(\d+)\.(\d+)$/);
    if (match && (Number(match[1]) > 3 || (Number(match[1]) === 3 && Number(match[2]) >= MIN_PYTHON_MINOR))) {
      return { command: cmd, args: prefix, version: `${match[1]}.${match[2]}` };
    }
  }
  return null;
}

function findUvBinary(options = {}) {
  const platform = options.platform || process.platform;
  const env = options.env || process.env;
  const homeDir = options.homeDir || os.homedir();
  const exeName = platform === "win32" ? "uv.exe" : "uv";
  const onPath = findOnPath([exeName], { env });
  if (onPath) {
    return onPath;
  }
  const managedUv = path.join(resolveRuntimeDir({ platform, env, homeDir }), "tools", exeName);
  return isFile(managedUv) ? managedUv : null;
}

function runProcessLogged(command, args, env, logFn, spawnFn = spawn) {
  return new Promise((resolve) => {
    const child = spawnFn(command, args, { env, shell: false, stdio: ["ignore", "pipe", "pipe"] });
    const onChunk = (chunk) => {
      if (logFn) {
        logFn(chunk.toString("utf8"));
      }
    };
    if (child.stdout) {
      child.stdout.on("data", onChunk);
    }
    if (child.stderr) {
      child.stderr.on("data", onChunk);
    }
    child.on("error", (err) => resolve({ code: 1, error: err.message }));
    child.on("exit", (code) => resolve({ code: typeof code === "number" ? code : 1 }));
  });
}

async function installStandaloneUv(toolsDir, env, platform, logFn, spawnFn = spawn) {
  fs.mkdirSync(toolsDir, { recursive: true });
  const installEnv = { ...env, UV_UNMANAGED_INSTALL: toolsDir, UV_NO_MODIFY_PATH: "1" };
  if (platform === "win32") {
    const res = await runProcessLogged(
      "powershell",
      [
        "-NoProfile",
        "-ExecutionPolicy",
        "ByPass",
        "-Command",
        "irm https://astral.sh/uv/install.ps1 | iex",
      ],
      installEnv,
      logFn,
      spawnFn
    );
    return res.code === 0 ? path.join(toolsDir, "uv.exe") : null;
  }
  const res = await runProcessLogged(
    "sh",
    ["-c", "curl -LsSf https://astral.sh/uv/install.sh | sh"],
    installEnv,
    logFn,
    spawnFn
  );
  return res.code === 0 ? path.join(toolsDir, "uv") : null;
}

async function provisionLocalRuntime(options = {}) {
  const platform = options.platform || process.platform;
  const env = options.env || process.env;
  const homeDir = options.homeDir || os.homedir();
  const log = options.log || (() => {});
  const spawnFn = options.spawnFn || spawn;
  const spawnSyncFn = options.spawnSyncFn || spawnSync;
  const runtimeDir = resolveRuntimeDir({ platform, env, homeDir });
  const venvDir = path.join(runtimeDir, "venv");
  const magExe = getVenvExecutable(venvDir, "magallan", platform);
  const pyExe = getVenvExecutable(venvDir, "python", platform);
  const pkgSpec = (env.MAGALLAN_PYPI_PACKAGE || "").trim() || "magallan-mcp";

  const py = findPython311({ env, platform, spawnSyncFn });
  if (py) {
    log(`[magallan] Using Python ${py.version} to set up isolated runtime...\n`);
    if (!isFile(pyExe)) {
      const mk = await runProcessLogged(py.command, [...py.args, "-m", "venv", venvDir], env, log, spawnFn);
      if (mk.code !== 0) {
        return { ok: false, message: "Failed to create Python virtual environment." };
      }
    }
    const inst = await runProcessLogged(
      pyExe,
      ["-m", "pip", "install", "--upgrade", pkgSpec],
      env,
      log,
      spawnFn
    );
    if (inst.code === 0 && isFile(magExe)) {
      return { ok: true, cmdSpec: { command: magExe, baseArgs: [], source: "managed" } };
    }
    return { ok: false, message: `pip failed installing ${pkgSpec}.` };
  }

  let uvBin = findUvBinary({ platform, env, homeDir });
  if (!uvBin) {
    log("[magallan] No Python 3.11+ found. Installing standalone uv runtime into AppData...\n");
    uvBin = await installStandaloneUv(path.join(runtimeDir, "tools"), env, platform, log, spawnFn);
  }
  if (!uvBin || !isFile(uvBin)) {
    return {
      ok: false,
      message: "Python 3.11+ or uv could not be installed automatically.",
    };
  }
  log("[magallan] Provisioning Python 3.12 + magallan-mcp via uv...\n");
  const venvRes = await runProcessLogged(
    uvBin,
    ["venv", "--python", "3.12", venvDir],
    env,
    log,
    spawnFn
  );
  if (venvRes.code !== 0) {
    return { ok: false, message: "uv failed creating isolated Python 3.12 runtime." };
  }
  const pipRes = await runProcessLogged(
    uvBin,
    ["pip", "install", "--python", pyExe, "--upgrade", pkgSpec],
    env,
    log,
    spawnFn
  );
  if (pipRes.code === 0 && isFile(magExe)) {
    return { ok: true, cmdSpec: { command: magExe, baseArgs: [], source: "managed" } };
  }
  return { ok: false, message: `uv failed installing ${pkgSpec}.` };
}

module.exports = {
  findOnPath,
  findPython311,
  findUvBinary,
  getVenvExecutable,
  provisionLocalRuntime,
  resolveAppDataBase,
  resolveCliCommand,
  resolveRuntimeDir,
};
