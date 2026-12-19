"use strict";

let vscodeDefault = null;
try {
  vscodeDefault = require("vscode");
} catch {
  vscodeDefault = null;
}
const { WatchManager, runJsonCommand } = require("./cli");
const { registerNativeMcpProvider } = require("./mcp");
const { resolveCliCommand } = require("./runtime");
const { MagallanSidebarProvider, formatStatusBarState } = require("./sidebar");
const { createActions } = require("./actions");
const { registerLanguageModelTools } = require("./lm_tools");

function getActiveWorkspaceFolder(vscode) {
  const folders = vscode.workspace.workspaceFolders || [];
  if (folders.length === 0) {
    return null;
  }
  const activeUri = vscode.window.activeTextEditor?.document?.uri;
  if (activeUri) {
    const matched = vscode.workspace.getWorkspaceFolder(activeUri);
    if (matched) {
      return matched;
    }
  }
  return folders[0];
}

function activate(context, deps = {}) {
  const vscode = deps.vscode || vscodeDefault;
  const resolveCli = deps.resolveCliCommand || resolveCliCommand;
  const runJson = deps.runJsonCommand || runJsonCommand;
  const output = vscode.window.createOutputChannel("Magallan");
  context.subscriptions.push(output);

  const state = {
    cmdSpec: null,
    status: null,
    workspaceRoot: "",
    workspaceName: "",
    alertedStopStamp: "",
  };

  let refreshTimer = null;
  let refreshInFlight = null;
  let disposed = false;

  const getUseLocal = () =>
    Boolean(vscode.workspace.getConfiguration("magallan").get("useLocalStorage"));

  const watchManager = new WatchManager({
    output,
    onStateChange: () => {
      renderUi();
    },
  });
  context.subscriptions.push({ dispose: () => watchManager.stopAll() });

  const getSnapshot = () => ({
    runtimeMissing: !state.cmdSpec,
    isWatching: state.workspaceRoot ? watchManager.isWatching(state.workspaceRoot) : false,
    workspaceName: state.workspaceName,
    status: state.status,
  });

  const statusBarItem = vscode.window.createStatusBarItem(
    vscode.StatusBarAlignment.Right,
    100
  );
  context.subscriptions.push(statusBarItem);

  const sidebarProvider = new MagallanSidebarProvider(vscode, getSnapshot);
  context.subscriptions.push(
    vscode.window.registerTreeDataProvider("magallan.sidebar", sidebarProvider)
  );

  function renderUi() {
    const bar = formatStatusBarState(getSnapshot());
    statusBarItem.text = bar.text;
    statusBarItem.tooltip = bar.tooltip;
    statusBarItem.command = bar.command;
    statusBarItem.show();
    sidebarProvider.refresh();
  }

  function scheduleNextPoll() {
    if (refreshTimer) {
      clearTimeout(refreshTimer);
      refreshTimer = null;
    }
    if (disposed) {
      return;
    }
    const isActive =
      (state.status && state.status.state === "running") ||
      (state.workspaceRoot && watchManager.isWatching(state.workspaceRoot));
    const delayMs = isActive ? 1500 : 12000;
    refreshTimer = setTimeout(() => {
      void refreshAll();
    }, delayMs);
    if (typeof refreshTimer.unref === "function") {
      refreshTimer.unref();
    }
  }

  async function maybeShowAlerts(folder, actions) {
    if (!state.status || !folder) {
      return;
    }
    if (state.status.state === "not_indexed") {
      const cfg = vscode.workspace.getConfiguration("magallan");
      const promptKey = `magallan.prompted.${folder.uri.fsPath}`;
      if (cfg.get("promptUnindexedWorkspace") && !context.workspaceState.get(promptKey)) {
        await context.workspaceState.update(promptKey, true);
        const choice = await vscode.window.showInformationMessage(
          `Index ${folder.name} with Magallan for fast AI code navigation?`,
          "Index Fast",
          "Choose Mode",
          "Dismiss"
        );
        if (choice === "Index Fast") {
          void actions.indexWorkspaceAction("fast");
        } else if (choice === "Choose Mode") {
          void actions.indexWorkspaceAction();
        }
      }
    }
    if (state.status.stop_reason && state.status.stopped_at) {
      if (state.alertedStopStamp !== state.status.stopped_at) {
        state.alertedStopStamp = state.status.stopped_at;
        const picked = await vscode.window.showWarningMessage(
          `Magallan stopped indexing ${folder.name}: ${state.status.stop_reason} (${state.status.stopped_at}).`,
          "Run Doctor",
          "Resume"
        );
        if (picked === "Run Doctor") {
          void actions.runDoctorAction();
        } else if (picked === "Resume") {
          void actions.resumeIndexingAction();
        }
      }
    }
  }

  let mcpHandle = { supported: false, fireChanged: () => {} };
  let actions = null;

  async function refreshAll() {
    if (refreshInFlight) {
      return refreshInFlight;
    }
    refreshInFlight = (async () => {
      try {
        const configuredPath =
          vscode.workspace.getConfiguration("magallan").get("executablePath") || "";
        const resolved = resolveCli({ configuredPath });
        state.cmdSpec = resolved && !resolved.needsBootstrap ? resolved : null;
        const folder = getActiveWorkspaceFolder(vscode);
        state.workspaceRoot = folder ? folder.uri.fsPath : "";
        state.workspaceName = folder ? folder.name : "";

        if (!state.cmdSpec || !folder) {
          state.status = null;
          renderUi();
          scheduleNextPoll();
          return;
        }

        const args = ["status", "--workspace", folder.uri.fsPath, "--json"];
        if (getUseLocal()) {
          args.push("--local");
        }
        const res = await runJson(state.cmdSpec, args, { cwd: folder.uri.fsPath, timeoutMs: 25000 });
        state.status = res.data;
        renderUi();
        scheduleNextPoll();

        if (
          state.status &&
          state.status.state === "healthy" &&
          vscode.workspace.getConfiguration("magallan").get("autoWatchOnOpen") &&
          !watchManager.isWatching(folder.uri.fsPath)
        ) {
          watchManager.start(state.cmdSpec, folder.uri.fsPath, { useLocal: getUseLocal() });
        }
        if (actions) {
          void maybeShowAlerts(folder, actions);
        }
      } catch (err) {
        output.appendLine(
          `[magallan] Refresh error: ${err && err.message ? err.message : String(err)}`
        );
        renderUi();
        scheduleNextPoll();
      } finally {
        refreshInFlight = null;
      }
    })();
    return refreshInFlight;
  }

  actions = createActions({
    vscode,
    output,
    watchManager,
    getCmdSpec: () => state.cmdSpec,
    getUseLocal,
    refreshAll,
    notifyMcpChanged: () => mcpHandle.fireChanged(),
  });

  // Always register every command BEFORE optional MCP/API-proposal hooks so commands never fail to register.
  const commandMap = {
    "magallan.openMenu": actions.openMenuAction,
    "magallan.refresh": refreshAll,
    "magallan.showStatus": actions.showStatusAction,
    "magallan.runDoctor": actions.runDoctorAction,
    "magallan.initMcp": actions.initMcpAction,
    "magallan.uninitMcp": actions.uninitMcpAction,
    "magallan.listWorkspaces": actions.listWorkspacesAction,
    "magallan.showConfig": actions.showConfigAction,
    "magallan.pruneWorkspaces": actions.pruneWorkspacesAction,
    "magallan.removeIndex": actions.removeIndexAction,
    "magallan.indexWorkspace": () => actions.indexWorkspaceAction(),
    "magallan.syncWorkspace": actions.syncWorkspaceAction,
    "magallan.toggleWatch": actions.toggleWatchAction,
    "magallan.pauseIndexing": actions.pauseIndexingAction,
    "magallan.resumeIndexing": actions.resumeIndexingAction,
    "magallan.rebuildIndex": actions.rebuildIndexAction,
    "magallan.compactIndex": actions.compactIndexAction,
    "magallan.backupIndex": actions.backupIndexAction,
    "magallan.restoreIndex": actions.restoreIndexAction,
    "magallan.searchZoom": actions.searchZoomAction,
    "magallan.repoOverview": actions.repoOverviewAction,
    "magallan.serviceZoom": actions.serviceZoomAction,
    "magallan.outlineZoom": actions.outlineZoomAction,
    "magallan.impactZoom": actions.impactZoomAction,
    "magallan.showZoom": actions.showZoomAction,
    "magallan.searchCodeZoom": actions.searchCodeZoomAction,
    "magallan.whereZoom": actions.whereZoomAction,
    "magallan.changesZoom": actions.changesZoomAction,
    "magallan.setupRuntime": actions.setupRuntimeAction,
  };
  for (const [cmdId, handler] of Object.entries(commandMap)) {
    context.subscriptions.push(vscode.commands.registerCommand(cmdId, handler));
  }

  mcpHandle = registerNativeMcpProvider(
    vscode,
    context,
    async () => ({
      cmdSpec: state.cmdSpec,
      useLocal: getUseLocal(),
    }),
    output
  );

  registerLanguageModelTools(vscode, context, {
    output,
    getCmdSpec: () => state.cmdSpec,
    getUseLocal,
    refreshAll,
    notifyMcpChanged: () => mcpHandle.fireChanged(),
    runTextCommand: deps.runTextCommand,
  });

  context.subscriptions.push(
    vscode.window.onDidChangeActiveTextEditor(() => void refreshAll()),
    vscode.workspace.onDidChangeWorkspaceFolders(() => {
      mcpHandle.fireChanged();
      void refreshAll();
    }),
    vscode.workspace.onDidChangeConfiguration((evt) => {
      if (evt.affectsConfiguration("magallan")) {
        mcpHandle.fireChanged();
        void refreshAll();
      }
    }),
    {
      dispose: () => {
        disposed = true;
        if (refreshTimer) {
          clearTimeout(refreshTimer);
          refreshTimer = null;
        }
      },
    }
  );

  renderUi();
  void refreshAll();

  return {
    getSnapshot,
    refreshAll,
    watchManager,
  };
}

function deactivate() {
  // Handled cleanly via context.subscriptions disposables.
}

module.exports = {
  activate,
  deactivate,
  getActiveWorkspaceFolder,
};
