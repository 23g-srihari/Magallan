"use strict";

const fs = require("node:fs");
const os = require("node:os");
const path = require("node:path");
const { spawn, spawnSync } = require("node:child_process");

const MIN_PYTHON_MINOR = 11;
const LOCK_STALE_MS = 10 * 60 * 1000;
const LOCK_WAIT_MS = 5 * 60 * 1000;
const LOCK_POLL_MS = 250;

function resolveRuntimeDir(options = {}) {
  const platform = options.platform || process.platform;
  const env = options.env || process.env;
  const homeDir = options.homeDir || os.homedir();
  const customDir = (env.MAGALLAN_DATA_DIR || "").trim();
  if (customDir) {
    return path.join(path.resolve(customDir), "runtime");
  }
  if (platform === "win32") {
    const localAppData = (env.LOCALAPPDATA || "").trim();
    const base = localAppData || path.join(homeDir, "AppData", "Local");
    return path.join(path.resolve(base), "Magallan", "runtime");
  }
  if (platform === "darwin") {
    return path.join(homeDir, "Library", "Application Support", "Magallan", "runtime");
  }
  const xdgData = (env.XDG_DATA_HOME || "").trim();
  const base = xdgData || path.join(homeDir, ".local", "share");
  return path.join(path.resolve(base), "magallan", "runtime");
}

function getVenvExecutable(venvDir, name, platform = process.platform) {
  if (platform === "win32") {
    return path.join(venvDir, "Scripts", `${name}.exe`);
  }
  return path.join(venvDir, "bin", name);
}

function isExecutableFile(filePath, platform = process.platform) {
  try {
    const stat = fs.statSync(filePath);
    if (!stat.isFile()) {
      return false;
    }
    if (platform !== "win32") {
      fs.accessSync(filePath, fs.constants.X_OK);
    }
    return true;
  } catch {
    return false;
  }
}

function isSelfShim(candidatePath, packageRoot, platform = process.platform) {
  const resolvedCandidate = path.resolve(candidatePath);
  const resolvedRoot = path.resolve(packageRoot);
  const normalize = (p) => (platform === "win32" ? p.toLowerCase() : p);
  if (normalize(resolvedCandidate).startsWith(normalize(resolvedRoot + path.sep))) {
    return true;
  }
  try {
    const real = fs.realpathSync(resolvedCandidate);
    if (normalize(real).startsWith(normalize(resolvedRoot + path.sep))) {
      return true;
    }
  } catch {
    return true;
  }
  const ext = path.extname(resolvedCandidate).toLowerCase();
  if (ext === ".cmd" || ext === ".bat" || ext === ".ps1" || ext === ".js" || ext === "") {
    try {
      const stat = fs.statSync(resolvedCandidate);
      if (stat.size <= 4096) {
        const snippet = fs.readFileSync(resolvedCandidate, "utf8");
        if (
          snippet.includes("magallan.js") ||
          snippet.includes("node_modules/magallan-mcp") ||
          snippet.includes("node_modules\\magallan-mcp")
        ) {
          return true;
        }
      }
    } catch {
      return false;
    }
  }
  return false;
}

function findMagallanOnPath(options = {}) {
  const env = options.env || process.env;
  const platform = options.platform || process.platform;
  const packageRoot = options.packageRoot || path.resolve(__dirname, "..");
  const rawPath = env.PATH || env.Path || "";
  if (!rawPath) {
    return null;
  }
  const candidates = platform === "win32" ? ["magallan.exe"] : ["magallan"];
  for (const dirEntry of rawPath.split(path.delimiter)) {
    const cleaned = dirEntry.trim().replace(/^"|"$/g, "");
    if (!cleaned) {
      continue;
    }
    for (const exeName of candidates) {
      const candidate = path.join(cleaned, exeName);
      if (
        isExecutableFile(candidate, platform) &&
        !isSelfShim(candidate, packageRoot, platform)
      ) {
        return candidate;
      }
    }
  }
  return null;
}

function findPython311(options = {}) {
  const env = options.env || process.env;
  const platform = options.platform || process.platform;
  const spawnSyncFn = options.spawnSyncFn || spawnSync;
  const customPython = (env.MAGALLAN_PYTHON || "").trim();
  const candidates = customPython
    ? [[customPython, []]]
    : platform === "win32"
      ? [
          ["python", []],
          ["python3", []],
          ["py", ["-3"]],
        ]
      : [
          ["python3", []],
          ["python", []],
        ];
  const probeCode = "import sys; print(f'{sys.version_info[0]}.{sys.version_info[1]}')";
  for (const [cmd, prefixArgs] of candidates) {
    const res = spawnSyncFn(cmd, [...prefixArgs, "-c", probeCode], {
      encoding: "utf8",
      shell: false,
      timeout: 10000,
    });
    if (res.status !== 0 || !res.stdout) {
      continue;
    }
    const match = String(res.stdout).trim().match(/^(\d+)\.(\d+)$/);
    if (!match) {
      continue;
    }
    const major = Number(match[1]);
    const minor = Number(match[2]);
    if (major > 3 || (major === 3 && minor >= MIN_PYTHON_MINOR)) {
      return { command: cmd, args: prefixArgs, version: `${major}.${minor}` };
    }
  }
  return null;
}

function formatMissingPythonMessage(platform = process.platform) {
  const hint =
    platform === "win32"
      ? "winget install Python.Python.3.12"
      : platform === "darwin"
        ? "brew install python@3.12"
        : "sudo apt install python3 python3-venv";
  return (
    "[magallan-mcp] Python 3.11+ is required to run Magallan locally.\n" +
    `Install Python 3.11+ (e.g. '${hint}') or install the CLI directly with:\n` +
    "  pip install magallan-mcp\n"
  );
}

function sleepSync(ms) {
  const shared = new Int32Array(new SharedArrayBuffer(4));
  Atomics.wait(shared, 0, 0, ms);
}

function withRuntimeLock(lockDir, callback, stderr = process.stderr) {
  fs.mkdirSync(path.dirname(lockDir), { recursive: true });
  const deadline = Date.now() + LOCK_WAIT_MS;
  let notifiedWait = false;
  while (true) {
    try {
      fs.mkdirSync(lockDir);
      break;
    } catch (err) {
      if (!err || err.code !== "EEXIST") {
        throw err;
      }
      try {
        const stat = fs.statSync(lockDir);
        if (Date.now() - stat.mtimeMs > LOCK_STALE_MS) {
          fs.rmSync(lockDir, { recursive: true, force: true });
          continue;
        }
      } catch {
        continue;
      }
      if (Date.now() >= deadline) {
        throw new Error("Timed out waiting for another Magallan runtime setup to finish.");
      }
      if (!notifiedWait && stderr) {
        notifiedWait = true;
        stderr.write("[magallan-mcp] Waiting for active runtime setup to finish...\n");
      }
      sleepSync(LOCK_POLL_MS);
    }
  }
  try {
    return callback();
  } finally {
    fs.rmSync(lockDir, { recursive: true, force: true });
  }
}

function runBootstrapStep(cmd, args, env, spawnSyncFn) {
  const res = spawnSyncFn(cmd, args, {
    env,
    shell: false,
    stdio: ["ignore", 2, 2],
  });
  if (res.error) {
    throw res.error;
  }
  if (res.status !== 0) {
    throw new Error(`Command '${cmd} ${args.join(" ")}' exited with status ${res.status}`);
  }
}

function ensureManagedMagallan(options) {
  const platform = options.platform || process.platform;
  const env = options.env || process.env;
  const homeDir = options.homeDir || os.homedir();
  const stderr = options.stderr || process.stderr;
  const spawnSyncFn = options.spawnSyncFn || spawnSync;
  const packageVersion = options.packageVersion;

  const runtimeDir = resolveRuntimeDir({ platform, env, homeDir });
  const venvDir = path.join(runtimeDir, "venv");
  const binPath = getVenvExecutable(venvDir, "magallan", platform);
  const pyPath = getVenvExecutable(venvDir, "python", platform);
  const markerPath = path.join(runtimeDir, "installed-spec.txt");
  const packageSpec = (env.MAGALLAN_PYPI_PACKAGE || "").trim() || `magallan-mcp==${packageVersion}`;

  const currentSpec = fs.existsSync(markerPath) ? fs.readFileSync(markerPath, "utf8").trim() : "";
  if (isExecutableFile(binPath, platform) && currentSpec === packageSpec) {
    return binPath;
  }

  return withRuntimeLock(
    path.join(runtimeDir, ".install.lock"),
    () => {
      const updatedSpec = fs.existsSync(markerPath)
        ? fs.readFileSync(markerPath, "utf8").trim()
        : "";
      if (isExecutableFile(binPath, platform) && updatedSpec === packageSpec) {
        return binPath;
      }
      const python = findPython311({ env, platform, spawnSyncFn });
      if (!python) {
        stderr.write(formatMissingPythonMessage(platform));
        return null;
      }
      stderr.write(`[magallan-mcp] Preparing isolated runtime (${packageSpec})...\n`);
      if (!isExecutableFile(pyPath, platform)) {
        runBootstrapStep(python.command, [...python.args, "-m", "venv", venvDir], env, spawnSyncFn);
      }
      runBootstrapStep(
        pyPath,
        ["-m", "pip", "install", "--quiet", "--upgrade", packageSpec],
        env,
        spawnSyncFn
      );
      fs.writeFileSync(markerPath, `${packageSpec}\n`, "utf8");
      return binPath;
    },
    stderr
  );
}

function resolveMagallanExecutable(options) {
  const env = options.env || process.env;
  const platform = options.platform || process.platform;
  const customBin = (env.MAGALLAN_BIN || "").trim();
  if (customBin && isExecutableFile(customBin, platform)) {
    return customBin;
  }
  const onPath = options.preferManaged ? null : findMagallanOnPath(options);
  if (onPath) {
    return onPath;
  }
  return ensureManagedMagallan(options);
}

function runForwarded(binPath, args, env = process.env) {
  return new Promise((resolve) => {
    const child = spawn(binPath, args, {
      env,
      shell: false,
      stdio: "inherit",
      windowsHide: false,
    });
    const onSigint = () => {
      if (!child.killed) {
        child.kill("SIGINT");
      }
    };
    const onSigterm = () => {
      if (!child.killed) {
        child.kill("SIGTERM");
      }
    };
    process.on("SIGINT", onSigint);
    process.on("SIGTERM", onSigterm);
    child.on("error", (err) => {
      process.removeListener("SIGINT", onSigint);
      process.removeListener("SIGTERM", onSigterm);
      process.stderr.write(`[magallan-mcp] Failed to start '${binPath}': ${err.message}\n`);
      resolve(1);
    });
    child.on("exit", (code, signal) => {
      process.removeListener("SIGINT", onSigint);
      process.removeListener("SIGTERM", onSigterm);
      if (typeof code === "number") {
        resolve(code);
      } else if (signal === "SIGINT") {
        resolve(130);
      } else {
        resolve(1);
      }
    });
  });
}

async function runCliWrapper(argv = process.argv.slice(2), options = {}) {
  const pkg = require("../package.json");
  const env = options.env || process.env;
  const preferManaged = Boolean((env.MAGALLAN_PYPI_PACKAGE || "").trim());
  try {
    const binPath = resolveMagallanExecutable({
      packageVersion: pkg.version,
      packageRoot: path.resolve(__dirname, ".."),
      preferManaged,
      ...options,
    });
    if (!binPath) {
      return 1;
    }
    return await runForwarded(binPath, argv, env);
  } catch (err) {
    const stderr = options.stderr || process.stderr;
    stderr.write(`[magallan-mcp] Setup failed: ${err && err.message ? err.message : String(err)}\n`);
    return 1;
  }
}

module.exports = {
  ensureManagedMagallan,
  findMagallanOnPath,
  findPython311,
  formatMissingPythonMessage,
  getVenvExecutable,
  isExecutableFile,
  isSelfShim,
  resolveMagallanExecutable,
  resolveRuntimeDir,
  runCliWrapper,
  withRuntimeLock,
};
