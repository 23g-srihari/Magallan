"use strict";

const assert = require("node:assert/strict");
const path = require("node:path");
const { test } = require("node:test");

const { buildSpawnArgs, runJsonCommand, runTextCommand } = require("../src/cli");
const { buildSidebarSections, formatStatusBarState } = require("../src/sidebar");

test("runTextCommand streams live stdout/stderr chunks via onOutput callback", async () => {
  const chunks = [];
  const res = await runTextCommand(
    {
      command: process.execPath,
      baseArgs: ["-e", "process.stdout.write('step-1\\n'); process.stderr.write('step-2\\n');"],
    },
    [],
    { onOutput: (text) => chunks.push(text) }
  );
  assert.equal(res.exitCode, 0);
  const combined = chunks.join("");
  assert.match(combined, /step-1/);
  assert.match(combined, /step-2/);
});

test("buildSpawnArgs wraps Windows .cmd wrappers cleanly via cmd.exe", () => {
  const exeCall = buildSpawnArgs({ command: "C:\\bin\\magallan.exe", baseArgs: [] }, ["status"], "win32");
  assert.equal(exeCall.command, "C:\\bin\\magallan.exe");
  assert.deepEqual(exeCall.args, ["status"]);

  const cmdCall = buildSpawnArgs({ command: "C:\\npm\\magallan.cmd", baseArgs: [] }, ["index"], "win32");
  assert.match(cmdCall.command.toLowerCase(), /cmd\.exe$/);
  assert.deepEqual(cmdCall.args.slice(0, 4), ["/d", "/s", "/c", "C:\\npm\\magallan.cmd"]);
  assert.equal(cmdCall.args[4], "index");
});

test("runJsonCommand parses JSON stdout cleanly even on exit code 2 (not_indexed)", async () => {
  const payload = JSON.stringify({ state: "not_indexed", mode: "none", indexed_files: 0 });
  const res = await runJsonCommand(
    {
      command: process.execPath,
      baseArgs: ["-e", `process.stdout.write(${JSON.stringify(payload)}); process.exit(2);`],
    },
    []
  );
  assert.equal(res.exitCode, 2);
  assert.deepEqual(res.data, { state: "not_indexed", mode: "none", indexed_files: 0 });
});

test("formatStatusBarState and buildSidebarSections cover every index & alert state", () => {
  assert.equal(formatStatusBarState({ workspaceName: "" }).text, "$(compass) Magallan");
  assert.equal(
    formatStatusBarState({ workspaceName: "Repo", runtimeMissing: true }).command,
    "magallan.setupRuntime"
  );
  assert.match(
    formatStatusBarState({
      workspaceName: "Repo",
      status: { state: "running", progress_pct: 42, indexed_files: 10, total_files: 24 },
    }).text,
    /42%/
  );
  assert.equal(
    formatStatusBarState({
      workspaceName: "Repo",
      isWatching: true,
      status: { state: "healthy" },
    }).text,
    "$(eye) Magallan: Watching"
  );
  assert.equal(
    formatStatusBarState({
      workspaceName: "Repo",
      status: { state: "paused", stop_reason: "Low SSD" },
    }).text,
    "$(debug-pause) Magallan: Paused"
  );

  const sections = buildSidebarSections({
    runtimeMissing: false,
    isWatching: false,
    workspaceName: "CodePack",
    status: {
      state: "paused",
      mode: "smart",
      storage_mode: "global",
      indexed_files: 50,
      total_files: 100,
      progress_pct: 50,
      ai_ready_pct: 25,
      backup_valid: true,
      stop_reason: "Low disk space",
    },
  });
  assert.equal(sections.length, 3);
  assert.equal(sections[0].label, "Index Status — CodePack");
  assert.ok(sections[0].children.some((c) => c.label === "Smart AI"));
  assert.ok(sections[0].children.some((c) => c.label === "Alert" && c.description === "Low disk space"));
  assert.ok(sections[1].children.some((c) => c.command === "magallan.resumeIndexing"));
  assert.ok(sections[1].children.some((c) => c.command === "magallan.changesZoom"));
  assert.equal(sections[2].children.length, 10);
});
