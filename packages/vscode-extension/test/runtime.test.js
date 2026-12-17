"use strict";

const assert = require("node:assert/strict");
const { EventEmitter } = require("node:events");
const fs = require("node:fs");
const os = require("node:os");
const path = require("node:path");
const { test } = require("node:test");

const {
  findPython311,
  findUvBinary,
  getVenvExecutable,
  provisionLocalRuntime,
  resolveAppDataBase,
  resolveCliCommand,
  resolveRuntimeDir,
} = require("../src/runtime");

test("resolveAppDataBase matches OS conventions and MAGALLAN_DATA_DIR override", () => {
  assert.equal(
    resolveAppDataBase({ platform: "win32", env: { LOCALAPPDATA: "C:\\Local" }, homeDir: "C:\\U" }),
    path.join(path.resolve("C:\\Local"), "Magallan")
  );
  assert.equal(
    resolveAppDataBase({ platform: "darwin", env: {}, homeDir: "/Users/dev" }),
    path.join("/Users/dev", "Library", "Application Support", "Magallan")
  );
  assert.equal(
    resolveAppDataBase({ platform: "linux", env: {}, homeDir: "/home/dev" }),
    path.join(path.resolve("/home/dev/.local/share"), "magallan")
  );
  assert.equal(
    resolveRuntimeDir({ platform: "linux", env: { MAGALLAN_DATA_DIR: "/opt/mag" } }),
    path.join(path.resolve("/opt/mag"), "runtime")
  );
});

test("resolveCliCommand prioritizes custom setting, then PATH, then managed venv", () => {
  const tmp = fs.mkdtempSync(path.join(os.tmpdir(), "magallan-vsc-rt-"));
  try {
    const custom = path.join(tmp, "custom.exe");
    const pathDir = path.join(tmp, "pathbin");
    const dataDir = path.join(tmp, "appdata");
    const managedExe = getVenvExecutable(
      path.join(dataDir, "runtime", "venv"),
      "magallan",
      process.platform
    );
    fs.mkdirSync(pathDir, { recursive: true });
    fs.mkdirSync(path.dirname(managedExe), { recursive: true });
    fs.writeFileSync(custom, "", "utf8");
    const pathBin = path.join(pathDir, process.platform === "win32" ? "magallan.exe" : "magallan");
    fs.writeFileSync(pathBin, "", "utf8");
    fs.writeFileSync(managedExe, "", "utf8");

    assert.equal(
      resolveCliCommand({ configuredPath: custom, env: { PATH: pathDir, MAGALLAN_DATA_DIR: dataDir } })
        .source,
      "setting"
    );
    assert.equal(
      resolveCliCommand({ configuredPath: "", env: { PATH: pathDir, MAGALLAN_DATA_DIR: dataDir } })
        .source,
      "path"
    );
    assert.equal(
      resolveCliCommand({ configuredPath: "", env: { PATH: "", MAGALLAN_DATA_DIR: dataDir } })
        .source,
      "managed"
    );
  } finally {
    fs.rmSync(tmp, { recursive: true, force: true });
  }
});

test("provisionLocalRuntime supports zero-Python machines via standalone uv", async () => {
  const tmp = fs.mkdtempSync(path.join(os.tmpdir(), "magallan-uv-boot-"));
  try {
    const dataDir = path.join(tmp, "appdata");
    const runtimeDir = path.join(dataDir, "runtime");
    const toolsDir = path.join(runtimeDir, "tools");
    const uvExe = path.join(toolsDir, process.platform === "win32" ? "uv.exe" : "uv");
    const venvDir = path.join(runtimeDir, "venv");
    const magExe = getVenvExecutable(venvDir, "magallan", process.platform);
    const pyExe = getVenvExecutable(venvDir, "python", process.platform);
    fs.mkdirSync(toolsDir, { recursive: true });
    fs.writeFileSync(uvExe, "", "utf8");

    assert.equal(
      findPython311({ env: {}, platform: "linux", spawnSyncFn: () => ({ status: 1, stdout: "" }) }),
      null
    );
    assert.equal(findUvBinary({ env: { PATH: "", MAGALLAN_DATA_DIR: dataDir } }), uvExe);

    const calls = [];
    const mockSpawn = (cmd, args) => {
      calls.push([cmd, ...args]);
      const child = new EventEmitter();
      child.stdout = new EventEmitter();
      child.stderr = new EventEmitter();
      if (args[0] === "venv") {
        fs.mkdirSync(path.dirname(pyExe), { recursive: true });
        fs.writeFileSync(pyExe, "", "utf8");
      } else if (args[0] === "pip") {
        fs.writeFileSync(magExe, "", "utf8");
      }
      queueMicrotask(() => child.emit("exit", 0));
      return child;
    };

    const res = await provisionLocalRuntime({
      env: { PATH: "", MAGALLAN_DATA_DIR: dataDir },
      spawnSyncFn: () => ({ status: 1, stdout: "" }),
      spawnFn: mockSpawn,
    });
    assert.equal(res.ok, true);
    assert.equal(res.cmdSpec.command, magExe);
    assert.equal(calls[0][1], "venv");
    assert.equal(calls[1][1], "pip");
  } finally {
    fs.rmSync(tmp, { recursive: true, force: true });
  }
});
