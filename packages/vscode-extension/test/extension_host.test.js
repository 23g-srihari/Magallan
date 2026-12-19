"use strict";

const assert = require("node:assert/strict");
const { EventEmitter } = require("node:events");
const fs = require("node:fs");
const path = require("node:path");
const { test } = require("node:test");

const { activate } = require("../src/extension");

function createMockVscode(workspaceRoot) {
  const registeredCommands = new Map();
  const registeredTools = new Map();
  const warnings = [];
  const infos = [];
  const mcpProviders = [];
  const workspaceStateStore = new Map();

  class MockEventEmitter {
    constructor() {
      this._emitter = new EventEmitter();
      this.event = (listener) => {
        this._emitter.on("fire", listener);
        return { dispose: () => this._emitter.off("fire", listener) };
      };
    }
    fire(data) {
      this._emitter.emit("fire", data);
    }
    dispose() {
      this._emitter.removeAllListeners();
    }
  }

  class MockTreeItem {
    constructor(label, collapsibleState) {
      this.label = label;
      this.collapsibleState = collapsibleState;
    }
  }

  class MockThemeIcon {
    constructor(id) {
      this.id = id;
    }
  }

  class MockMcpStdioServerDefinition {
    constructor(label, command, args, env, version) {
      this.label = label;
      this.command = command;
      this.args = args;
      this.env = env;
      this.version = version;
    }
  }

  const vscode = {
    EventEmitter: MockEventEmitter,
    TreeItem: MockTreeItem,
    ThemeIcon: MockThemeIcon,
    TreeItemCollapsibleState: { None: 0, Collapsed: 1, Expanded: 2 },
    StatusBarAlignment: { Left: 1, Right: 2 },
    ConfigurationTarget: { Global: 1, Workspace: 2 },
    ProgressLocation: { Notification: 15 },
    McpStdioServerDefinition: MockMcpStdioServerDefinition,
    window: {
      activeTextEditor: null,
      createOutputChannel: () => ({ append: () => {}, appendLine: () => {}, show: () => {}, dispose: () => {} }),
      createStatusBarItem: () => ({ show: () => {}, dispose: () => {}, text: "", tooltip: "", command: "" }),
      registerTreeDataProvider: () => ({ dispose: () => {} }),
      onDidChangeActiveTextEditor: () => ({ dispose: () => {} }),
      showInformationMessage: async (msg) => {
        infos.push(msg);
        return undefined;
      },
      showWarningMessage: async (msg) => {
        warnings.push(msg);
        return undefined;
      },
      showErrorMessage: async () => undefined,
      withProgress: async (_opts, task) => task(),
    },
    workspace: {
      workspaceFolders: [{ name: "DemoRepo", uri: { fsPath: workspaceRoot } }],
      getConfiguration: () => ({
        get: (key) => (key === "promptUnindexedWorkspace" ? true : key === "useLocalStorage" ? false : ""),
      }),
      getWorkspaceFolder: () => ({ name: "DemoRepo", uri: { fsPath: workspaceRoot } }),
      onDidChangeWorkspaceFolders: () => ({ dispose: () => {} }),
      onDidChangeConfiguration: () => ({ dispose: () => {} }),
    },
    commands: {
      registerCommand: (id, fn) => {
        registeredCommands.set(id, fn);
        return { dispose: () => {} };
      },
      executeCommand: async (id, ...args) => registeredCommands.get(id)(...args),
    },
    lm: {
      registerMcpServerDefinitionProvider: (id, provider) => {
        mcpProviders.push({ id, provider });
        return { dispose: () => {} };
      },
      registerTool: (name, tool) => {
        registeredTools.set(name, tool);
        return { dispose: () => {} };
      },
    },
  };

  return { vscode, registeredCommands, registeredTools, warnings, infos, mcpProviders, workspaceStateStore };
}

test("activate registers all commands, native MCP server, and fires stop alert once per incident", async () => {
  const pkg = JSON.parse(fs.readFileSync(path.resolve(__dirname, "..", "package.json"), "utf8"));
  const mock = createMockVscode("C:\\Projects\\DemoRepo");
  const context = {
    subscriptions: [],
    workspaceState: {
      get: (k) => mock.workspaceStateStore.get(k),
      update: async (k, v) => {
        mock.workspaceStateStore.set(k, v);
      },
    },
  };

  const pausedStatus = {
    state: "paused",
    mode: "fast",
    storage_mode: "global",
    indexed_files: 10,
    total_files: 100,
    progress_pct: 10,
    ai_ready_pct: 0,
    backup_valid: false,
    has_backup: false,
    stopped_at: "2026-12-17T10:00:00Z",
    stop_reason: "Low disk space on index drive",
  };

  const api = activate(context, {
    vscode: mock.vscode,
    resolveCliCommand: () => ({ command: "magallan.exe", baseArgs: [], source: "path" }),
    runJsonCommand: async () => ({ exitCode: 0, data: pausedStatus, stdout: "", stderr: "" }),
  });

  await api.refreshAll();
  await api.refreshAll();

  const expectedCommands = pkg.contributes.commands.map((c) => c.command);
  for (const cmdId of expectedCommands) {
    assert.ok(mock.registeredCommands.has(cmdId), `Missing registered command: ${cmdId}`);
  }
  const expectedTools = pkg.contributes.languageModelTools.map((t) => t.name);
  for (const toolName of expectedTools) {
    assert.ok(mock.registeredTools.has(toolName), `Missing registered LM tool: ${toolName}`);
  }
  assert.equal(mock.warnings.length, 1);
  assert.equal(mock.mcpProviders.length, 1);

  const defs = await mock.mcpProviders[0].provider.provideMcpServerDefinitions();
  assert.equal(defs.length, 1);
  assert.equal(defs[0].command, "magallan.exe");
  assert.deepEqual(defs[0].args, ["serve", "--workspace", "C:\\Projects\\DemoRepo"]);

  for (const sub of context.subscriptions) {
    if (sub && typeof sub.dispose === "function") {
      sub.dispose();
    }
  }
});

test("activate still registers all commands even if vscode.lm throws proposal error", async () => {
  const pkg = JSON.parse(fs.readFileSync(path.resolve(__dirname, "..", "package.json"), "utf8"));
  const mock = createMockVscode("C:\\Projects\\DemoRepo");
  mock.vscode.lm.registerMcpServerDefinitionProvider = () => {
    throw new Error("Extension cannot use API proposal");
  };
  const context = {
    subscriptions: [],
    workspaceState: {
      get: () => undefined,
      update: async () => {},
    },
  };

  activate(context, {
    vscode: mock.vscode,
    resolveCliCommand: () => null,
  });

  const expectedCommands = pkg.contributes.commands.map((c) => c.command);
  assert.equal(expectedCommands.length, 29);
  for (const cmdId of expectedCommands) {
    assert.ok(mock.registeredCommands.has(cmdId), `Missing registered command: ${cmdId}`);
  }

  for (const sub of context.subscriptions) {
    if (sub && typeof sub.dispose === "function") {
      sub.dispose();
    }
  }
});

test("magallan_index tool requires explicit modal approval and honors user mode or plan choice", async () => {
  const mock = createMockVscode("C:\\Projects\\DemoRepo");
  const executedCalls = [];
  const context = {
    subscriptions: [],
    workspaceState: { get: () => undefined, update: async () => {} },
  };
  activate(context, {
    vscode: mock.vscode,
    resolveCliCommand: () => ({ command: "magallan.exe", baseArgs: [], source: "path" }),
    runJsonCommand: async () => ({ exitCode: 0, data: null, stdout: "", stderr: "" }),
    runTextCommand: async (_cmd, args) => {
      executedCalls.push(args);
      return { exitCode: 0, stdout: "ok", stderr: "" };
    },
  });

  const indexTool = mock.registeredTools.get("magallan_index");
  // Default mock returns undefined -> user cancelled -> zero CLI calls!
  const declined = await indexTool.invoke({ input: { mode: "fast" } }, undefined);
  assert.equal(executedCalls.length, 0);
  assert.match(declined.content[0].value, /cancelled or not approved/i);

  // User overrides AI suggestion ('fast') with Smart mode
  mock.vscode.window.showInformationMessage = async () => "Index Smart (Local AI)";
  await indexTool.invoke({ input: { mode: "fast" } }, undefined);
  assert.deepEqual(executedCalls[0], [
    "index",
    "--mode",
    "smart",
    "--yes",
    "--workspace",
    "C:\\Projects\\DemoRepo",
  ]);

  for (const sub of context.subscriptions) {
    if (sub && typeof sub.dispose === "function") {
      sub.dispose();
    }
  }
});
