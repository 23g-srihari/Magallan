"use strict";

const path = require("node:path");
const { runTextCommand } = require("./cli");
const { connectEditorViaInit } = require("./mcp");
const { provisionLocalRuntime } = require("./runtime");

async function pickWorkspaceFolder(vscode) {
  const folders = vscode.workspace.workspaceFolders || [];
  if (folders.length === 0) {
    vscode.window.showWarningMessage("Open a code folder first to use Magallan.");
    return null;
  }
  if (folders.length === 1) {
    return folders[0];
  }
  const activeUri = vscode.window.activeTextEditor?.document?.uri;
  if (activeUri) {
    const activeFolder = vscode.workspace.getWorkspaceFolder(activeUri);
    if (activeFolder) {
      return activeFolder;
    }
  }
  const picked = await vscode.window.showQuickPick(
    folders.map((folder) => ({
      label: folder.name,
      description: folder.uri.fsPath,
      folder,
    })),
    { placeHolder: "Select workspace folder for Magallan" }
  );
  return picked ? picked.folder : null;
}

function getEditorContextDefaults(vscode, folderRoot) {
  const editor = vscode.window.activeTextEditor;
  if (!editor || !editor.document) {
    return { relFile: "", relFolder: "", word: "" };
  }
  let relFile = "";
  let relFolder = "";
  if (folderRoot && editor.document.uri && editor.document.uri.fsPath) {
    const rel = path.relative(folderRoot, editor.document.uri.fsPath).replace(/\\/g, "/");
    if (rel && !rel.startsWith("..")) {
      relFile = rel;
      const parent = path.posix.dirname(rel);
      relFolder = parent === "." ? "" : parent;
    }
  }
  let word = "";
  const range = editor.document.getWordRangeAtPosition?.(editor.selection.active);
  if (range) {
    word = editor.document.getText(range);
  }
  return { relFile, relFolder, word };
}

async function openResultDocument(vscode, titleText, resultOrText) {
  let body = "";
  if (typeof resultOrText === "string") {
    body = resultOrText.trim();
  } else if (resultOrText) {
    const outText = (resultOrText.stdout || "").trim();
    const errText = (resultOrText.stderr || "").trim();
    body = [outText, errText].filter(Boolean).join("\n\n");
    if (!body) {
      body = `Command exited with code ${resultOrText.exitCode} (no output). Check View -> Output -> Magallan for logs.`;
    }
  }
  const content = `# ${titleText}\n\n${body}\n`;
  const doc = await vscode.workspace.openTextDocument({
    language: "markdown",
    content,
  });
  await vscode.window.showTextDocument(doc, { preview: true });
}

function extractLatestStatusLine(chunk) {
  const lines = chunk
    .replace(/\r/g, "\n")
    .split("\n")
    .map((line) => line.trim())
    .filter(Boolean);
  return lines.length > 0 ? lines[lines.length - 1] : "";
}

async function runWithProgress(vscode, title, cmdSpec, args, cwd, output, revealOutput = true) {
  if (output) {
    output.appendLine(`\n[magallan] > ${cmdSpec.command} ${args.join(" ")}`);
    if (revealOutput) {
      output.show(true);
    }
  }
  return vscode.window.withProgress(
    { location: vscode.ProgressLocation.Notification, title, cancellable: true },
    async (progress, token) => {
      progress.report({ message: "Starting..." });
      const res = await runTextCommand(cmdSpec, args, {
        cwd,
        cancellationToken: token,
        onOutput: (chunk) => {
          if (output) {
            output.append(chunk);
          }
          const latest = extractLatestStatusLine(chunk);
          if (latest) {
            progress.report({ message: latest.slice(0, 120) });
          }
        },
      });
      if (output) {
        output.appendLine(`[magallan] Finished (exit=${res.exitCode}).`);
      }
      return res;
    }
  );
}

async function ensureCommandReady(ctx) {
  const cmdSpec = ctx.getCmdSpec();
  if (cmdSpec) {
    return cmdSpec;
  }
  const picked = await ctx.vscode.window.showWarningMessage(
    "Magallan CLI is not set up yet. Auto-install an isolated local runtime now?",
    "Auto-Setup Runtime",
    "Browse Executable",
    "Cancel"
  );
  if (picked === "Auto-Setup Runtime") {
    return ctx.setupRuntimeAction();
  }
  if (picked === "Browse Executable") {
    const uris = await ctx.vscode.window.showOpenDialog({
      canSelectMany: false,
      openLabel: "Select magallan executable",
    });
    if (uris && uris[0]) {
      await ctx.vscode.workspace
        .getConfiguration("magallan")
        .update("executablePath", uris[0].fsPath, ctx.vscode.ConfigurationTarget.Global);
      await ctx.refreshAll();
      return ctx.getCmdSpec();
    }
  }
  return null;
}

function createActions(ctx) {
  const { vscode, output, watchManager } = ctx;

  let setupInFlight = null;

  async function setupRuntimeAction() {
    if (setupInFlight) {
      return setupInFlight;
    }
    output.show(true);
    setupInFlight = vscode.window
      .withProgress(
        {
          location: vscode.ProgressLocation.Notification,
          title: "Magallan: Setting up local runtime...",
          cancellable: false,
        },
        async (progress) => {
          progress.report({ message: "Preparing isolated environment..." });
          return provisionLocalRuntime({
            log: (text) => {
              output.append(text);
              const latest = extractLatestStatusLine(text);
              if (latest) {
                progress.report({ message: latest.slice(0, 120) });
              }
            },
          });
        }
      )
      .then(async (res) => {
        await ctx.refreshAll();
        if (res.ok) {
          const folder = (vscode.workspace.workspaceFolders || [])[0];
          if (folder) {
            await connectEditorViaInit(res.cmdSpec, folder.uri.fsPath, ctx.getUseLocal(), output);
          }
          vscode.window.showInformationMessage("Magallan runtime and AI Editor MCP are ready.");
          ctx.notifyMcpChanged();
          return res.cmdSpec;
        }
        vscode.window.showErrorMessage(
          `Magallan setup could not finish: ${res.message}. Install Python 3.11+ or run 'pip install magallan-mcp'.`
        );
        return null;
      })
      .finally(() => {
        setupInFlight = null;
      });
    return setupInFlight;
  }

  async function indexWorkspaceAction(preselectedMode) {
    const cmdSpec = await ensureCommandReady({ ...ctx, setupRuntimeAction });
    const folder = await pickWorkspaceFolder(vscode);
    if (!cmdSpec || !folder) {
      return;
    }
    let mode = preselectedMode;
    if (!mode) {
      const choice = await vscode.window.showQuickPick(
        [
          {
            label: "$(zap) Fast Mode (Recommended first)",
            description: "Instant exact + AST + call graph search, light RAM",
            value: "fast",
          },
          {
            label: "$(sparkle) Smart Mode (Local AI)",
            description: "Adds local ONNX semantic vectors + cross-encoder reranking",
            value: "smart",
          },
          {
            label: "$(graph) Preview Plan (--plan)",
            description: "Inspect file count and estimated time first",
            value: "plan",
          },
        ],
        { placeHolder: `Index ${folder.name} with Magallan` }
      );
      if (!choice) {
        return;
      }
      mode = choice.value;
    }
    const localFlags = ctx.getUseLocal() ? ["--local"] : [];
    if (mode === "plan") {
      const plan = await runWithProgress(
        vscode,
        `Magallan: Estimating ${folder.name}...`,
        cmdSpec,
        ["index", "--workspace", folder.uri.fsPath, "--plan", ...localFlags],
        folder.uri.fsPath,
        output
      );
      await openResultDocument(vscode, `Magallan Index Plan — ${folder.name}`, plan);
      return;
    }
    const result = await runWithProgress(
      vscode,
      `Magallan: Indexing ${folder.name} (${mode})...`,
      cmdSpec,
      ["index", "--workspace", folder.uri.fsPath, "--mode", mode, "--yes", ...localFlags],
      folder.uri.fsPath,
      output,
      true
    );
    await ctx.refreshAll();
    if (result.exitCode === 0) {
      await connectEditorViaInit(cmdSpec, folder.uri.fsPath, ctx.getUseLocal(), output);
      ctx.notifyMcpChanged();
      vscode.window.showInformationMessage(
        `Magallan finished indexing ${folder.name} (${mode}) and connected AI Editor MCP.`
      );
    } else {
      vscode.window.showErrorMessage(
        `Magallan indexing reported an issue: ${(result.stderr || result.stdout).trim()}`
      );
    }
  }

  async function simpleLifecycleAction(subcommand, label, argsExtra = []) {
    const cmdSpec = await ensureCommandReady({ ...ctx, setupRuntimeAction });
    const folder = await pickWorkspaceFolder(vscode);
    if (!cmdSpec || !folder) {
      return;
    }
    const localFlags = ctx.getUseLocal() ? ["--local"] : [];
    const res = await runWithProgress(
      vscode,
      `Magallan: ${label}...`,
      cmdSpec,
      [subcommand, "--workspace", folder.uri.fsPath, ...localFlags, ...argsExtra],
      folder.uri.fsPath,
      output,
      ["rebuild", "resume", "sync", "restore"].includes(subcommand)
    );
    await ctx.refreshAll();
    const message = (res.stdout || res.stderr).trim();
    if (res.exitCode === 0) {
      vscode.window.showInformationMessage(message.split(/\r?\n/)[0] || `Magallan ${subcommand} done.`);
    } else {
      vscode.window.showErrorMessage(message || `Magallan ${subcommand} failed.`);
    }
  }

  async function openTextCommandAction(subcommand, title, argsExtra = [], requireFolder = true) {
    const cmdSpec = await ensureCommandReady({ ...ctx, setupRuntimeAction });
    if (!cmdSpec) {
      return;
    }
    let root = process.cwd();
    const args = [subcommand];
    if (requireFolder) {
      const folder = await pickWorkspaceFolder(vscode);
      if (!folder) {
        return;
      }
      root = folder.uri.fsPath;
      args.push("--workspace", root);
      if (ctx.getUseLocal()) {
        args.push("--local");
      }
    }
    args.push(...argsExtra);
    const res = await runWithProgress(vscode, `Magallan: ${title}...`, cmdSpec, args, root, output);
    await openResultDocument(vscode, `Magallan ${title}`, res);
  }

  async function promptedZoomAction(subcommand, label, promptText, defaultKind) {
    const cmdSpec = await ensureCommandReady({ ...ctx, setupRuntimeAction });
    const folder = await pickWorkspaceFolder(vscode);
    if (!cmdSpec || !folder) {
      return;
    }
    const defaults = getEditorContextDefaults(vscode, folder.uri.fsPath);
    const initial =
      defaultKind === "file"
        ? defaults.relFile
        : defaultKind === "folder"
          ? defaults.relFolder
          : defaultKind === "word"
            ? defaults.word
            : "";
    const query = await vscode.window.showInputBox({
      prompt: promptText,
      value: initial,
      placeHolder: promptText,
    });
    if (!query || !query.trim()) {
      return;
    }
    const localFlags = ctx.getUseLocal() ? ["--local"] : [];
    const cliArgs = subcommand
      ? [subcommand, query.trim(), "--workspace", folder.uri.fsPath, ...localFlags]
      : [query.trim(), "--workspace", folder.uri.fsPath, ...localFlags];
    const res = await runWithProgress(
      vscode,
      `Magallan: ${label} "${query.trim()}"...`,
      cmdSpec,
      cliArgs,
      folder.uri.fsPath,
      output
    );
    await openResultDocument(vscode, `Magallan ${label} — ${query.trim()}`, res);
  }

  async function toggleWatchAction() {
    const cmdSpec = await ensureCommandReady({ ...ctx, setupRuntimeAction });
    const folder = await pickWorkspaceFolder(vscode);
    if (!cmdSpec || !folder) {
      return;
    }
    const root = folder.uri.fsPath;
    if (watchManager.isWatching(root)) {
      watchManager.stop(root);
      vscode.window.showInformationMessage(`Magallan stopped watching ${folder.name}.`);
      return;
    }
    watchManager.start(cmdSpec, root, { useLocal: ctx.getUseLocal() });
    output.show(true);
    vscode.window.showInformationMessage(`Magallan is watching ${folder.name} live.`);
  }

  async function initMcpAction() {
    const cmdSpec = await ensureCommandReady({ ...ctx, setupRuntimeAction });
    const folder = await pickWorkspaceFolder(vscode);
    if (!cmdSpec || !folder) {
      return;
    }
    const res = await connectEditorViaInit(cmdSpec, folder.uri.fsPath, ctx.getUseLocal(), output);
    ctx.notifyMcpChanged();
    if (res.exitCode === 0) {
      vscode.window.showInformationMessage(`Magallan MCP connected for ${folder.name}.`);
    } else {
      vscode.window.showErrorMessage((res.stderr || res.stdout).trim() || "Magallan init failed.");
    }
  }

  async function uninitMcpAction() {
    const cmdSpec = await ensureCommandReady({ ...ctx, setupRuntimeAction });
    const folder = await pickWorkspaceFolder(vscode);
    if (!cmdSpec || !folder) {
      return;
    }
    const choice = await vscode.window.showQuickPick(
      [
        { label: `Disconnect ${folder.name} only`, args: [] },
        { label: "Disconnect all workspaces & editors (--all)", args: ["--all"] },
      ],
      { placeHolder: "Disconnect Magallan MCP configuration" }
    );
    if (!choice) {
      return;
    }
    await simpleLifecycleAction("uninit", "Disconnecting MCP", choice.args);
    ctx.notifyMcpChanged();
  }

  async function backupIndexAction() {
    const cmdSpec = await ensureCommandReady({ ...ctx, setupRuntimeAction });
    const folder = await pickWorkspaceFolder(vscode);
    if (!cmdSpec || !folder) {
      return;
    }
    const choice = await vscode.window.showQuickPick(
      [
        { label: "Create verified .bak snapshot", args: [] },
        { label: "Delete existing .bak snapshot (--delete)", args: ["--delete", "--yes"] },
      ],
      { placeHolder: `Backup options for ${folder.name}` }
    );
    if (!choice) {
      return;
    }
    await simpleLifecycleAction("backup", `Backup (${folder.name})`, choice.args);
  }

  async function restoreIndexAction() {
    const cmdSpec = await ensureCommandReady({ ...ctx, setupRuntimeAction });
    const folder = await pickWorkspaceFolder(vscode);
    if (!cmdSpec || !folder) {
      return;
    }
    const choice = await vscode.window.showQuickPick(
      [
        { label: "Repair damaged index (safe)", args: ["--yes"] },
        { label: "Restore directly from verified .bak backup", args: ["--from-backup", "--yes"] },
      ],
      { placeHolder: `Choose restore mode for ${folder.name}` }
    );
    if (!choice) {
      return;
    }
    await simpleLifecycleAction("restore", `Restoring ${folder.name}`, choice.args);
  }

  async function rebuildIndexAction() {
    const cmdSpec = await ensureCommandReady({ ...ctx, setupRuntimeAction });
    const folder = await pickWorkspaceFolder(vscode);
    if (!cmdSpec || !folder) {
      return;
    }
    const confirm = await vscode.window.showWarningMessage(
      `Rebuild Magallan index for ${folder.name} from scratch?`,
      { modal: true },
      "Fast Rebuild",
      "Smart Rebuild"
    );
    if (!confirm) {
      return;
    }
    const mode = confirm.startsWith("Smart") ? "smart" : "fast";
    await simpleLifecycleAction("rebuild", `Rebuilding ${folder.name} (${mode})`, [
      "--mode",
      mode,
      "--yes",
    ]);
  }

  async function removeIndexAction() {
    const cmdSpec = await ensureCommandReady({ ...ctx, setupRuntimeAction });
    const folder = await pickWorkspaceFolder(vscode);
    if (!cmdSpec || !folder) {
      return;
    }
    const confirm = await vscode.window.showWarningMessage(
      `Delete stored Magallan index for ${folder.name}?`,
      { modal: true },
      "Delete (Keep .bak)",
      "Delete Everything"
    );
    if (!confirm) {
      return;
    }
    const args = confirm.includes("Keep") ? ["--keep-backup", "--yes"] : ["--yes"];
    await simpleLifecycleAction("remove", `Removing ${folder.name} index`, args);
  }

  async function pruneWorkspacesAction() {
    const cmdSpec = await ensureCommandReady({ ...ctx, setupRuntimeAction });
    if (!cmdSpec) {
      return;
    }
    const confirm = await vscode.window.showWarningMessage(
      "Remove stored indexes for missing/deleted project folders?",
      { modal: true },
      "Prune"
    );
    if (!confirm) {
      return;
    }
    await openTextCommandAction("prune", "Prune Workspaces", ["--yes"], false);
  }

  async function openMenuAction() {
    const items = [
      { label: "$(play) Index Workspace (Fast / Smart)", cmd: "magallan.indexWorkspace" },
      { label: "$(eye) Start / Stop Live Watch", cmd: "magallan.toggleWatch" },
      { label: "$(sync) Sync Changes Now", cmd: "magallan.syncWorkspace" },
      { label: "$(comment-discussion) Ask Anything ($0.00 Auto-Router)", cmd: "magallan.searchZoom" },
      { label: "$(map) Zoom 1 — Repo Overview", cmd: "magallan.repoOverview" },
      { label: "$(folder-opened) Zoom 2 — Service Overview", cmd: "magallan.serviceZoom" },
      { label: "$(list-flat) Zoom 3 — File Outline", cmd: "magallan.outlineZoom" },
      { label: "$(references) Zoom 4 — Impact & Callers", cmd: "magallan.impactZoom" },
      { label: "$(symbol-method) Zoom 5 — Show Exact Symbol", cmd: "magallan.showZoom" },
      { label: "$(search) Zoom 6 — Search Code", cmd: "magallan.searchCodeZoom" },
      { label: "$(location) Zoom 7 — Where (file:line)", cmd: "magallan.whereZoom" },
      { label: "$(git-commit) Zoom 8 — Recent Git Changes", cmd: "magallan.changesZoom" },
      { label: "$(pulse) Show Full Status", cmd: "magallan.showStatus" },
      { label: "$(heart) Run Doctor Health Check", cmd: "magallan.runDoctor" },
      { label: "$(plug) Connect AI Editor MCP (init)", cmd: "magallan.initMcp" },
      { label: "$(debug-pause) Pause Indexing", cmd: "magallan.pauseIndexing" },
      { label: "$(debug-continue) Resume Indexing", cmd: "magallan.resumeIndexing" },
      { label: "$(archive) Compact Index DB", cmd: "magallan.compactIndex" },
      { label: "$(shield) Backup Index (.bak)", cmd: "magallan.backupIndex" },
      { label: "$(history) Restore / Repair Index", cmd: "magallan.restoreIndex" },
      { label: "$(tools) Rebuild Index From Scratch", cmd: "magallan.rebuildIndex" },
      { label: "$(list-tree) List Indexed Workspaces", cmd: "magallan.listWorkspaces" },
      { label: "$(gear) Show Storage Config", cmd: "magallan.showConfig" },
      { label: "$(clear-all) Prune Deleted Workspaces", cmd: "magallan.pruneWorkspaces" },
      { label: "$(trash) Remove Stored Index", cmd: "magallan.removeIndex" },
      { label: "$(debug-disconnect) Disconnect AI Editor MCP (uninit)", cmd: "magallan.uninitMcp" },
    ];
    const picked = await vscode.window.showQuickPick(items, {
      placeHolder: "Magallan — Choose an action",
    });
    if (picked) {
      await vscode.commands.executeCommand(picked.cmd);
    }
  }

  return {
    setupRuntimeAction,
    indexWorkspaceAction,
    syncWorkspaceAction: () => simpleLifecycleAction("sync", "Syncing workspace"),
    toggleWatchAction,
    pauseIndexingAction: () => simpleLifecycleAction("pause", "Pausing indexing"),
    resumeIndexingAction: () => simpleLifecycleAction("resume", "Resuming indexing"),
    compactIndexAction: () => simpleLifecycleAction("compact", "Compacting index DB"),
    backupIndexAction,
    restoreIndexAction,
    rebuildIndexAction,
    removeIndexAction,
    pruneWorkspacesAction,
    showStatusAction: () => openTextCommandAction("status", "Status"),
    runDoctorAction: () => openTextCommandAction("doctor", "Doctor"),
    listWorkspacesAction: () => openTextCommandAction("workspaces", "Workspaces", [], false),
    showConfigAction: () => openTextCommandAction("config", "Config"),
    searchZoomAction: () =>
      promptedZoomAction(
        null,
        "Ask",
        "Ask Magallan anything (auto-routed across Zoom 1-8)",
        "word"
      ),
    repoOverviewAction: () => openTextCommandAction("overview", "Repo Overview"),
    serviceZoomAction: () =>
      promptedZoomAction("service", "Service Overview", "Folder path or service prompt", "folder"),
    outlineZoomAction: () =>
      promptedZoomAction("outline", "File Outline", "File path to outline", "file"),
    impactZoomAction: () =>
      promptedZoomAction("impact", "Impact & Callers", "Symbol name to trace callers & tests", "word"),
    showZoomAction: () =>
      promptedZoomAction("show", "Symbol Source", "Function, method, or class name", "word"),
    searchCodeZoomAction: () =>
      promptedZoomAction("search", "Search Code", "Search query (concept or keywords)", "none"),
    whereZoomAction: () =>
      promptedZoomAction("where", "Where Locations", "Exact token, symbol, or error code", "word"),
    changesZoomAction: () => openTextCommandAction("changes", "Recent Changes", ["--last-commit"]),
    initMcpAction,
    uninitMcpAction,
    openMenuAction,
  };
}

module.exports = {
  createActions,
  getEditorContextDefaults,
  pickWorkspaceFolder,
};
