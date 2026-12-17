"use strict";

function formatStatusBarState({ runtimeMissing, isWatching, workspaceName, status }) {
  if (!workspaceName) {
    return {
      text: "$(compass) Magallan",
      tooltip: "Open a project folder to use Magallan",
      command: "magallan.openMenu",
    };
  }
  if (runtimeMissing) {
    return {
      text: "$(warning) Magallan: Setup Needed",
      tooltip: "Click to auto-setup Magallan local runtime",
      command: "magallan.setupRuntime",
    };
  }
  if (!status || status.state === "not_indexed") {
    return {
      text: "$(compass) Magallan: Index Repo",
      tooltip: `Index ${workspaceName} with Magallan`,
      command: "magallan.indexWorkspace",
    };
  }
  if (status.state === "running") {
    const pct = Number(status.progress_pct || 0).toFixed(0);
    return {
      text: `$(sync~spin) Magallan: ${pct}%`,
      tooltip: `Indexing ${workspaceName} (${status.indexed_files || 0}/${status.total_files || 0} files)`,
      command: "magallan.openMenu",
    };
  }
  if (isWatching) {
    return {
      text: "$(eye) Magallan: Watching",
      tooltip: `Live watching ${workspaceName} — click for actions`,
      command: "magallan.openMenu",
    };
  }
  if (status.state === "paused" || status.state === "interrupted") {
    return {
      text: "$(debug-pause) Magallan: Paused",
      tooltip: status.stop_reason || status.message || "Click to resume indexing",
      command: "magallan.openMenu",
    };
  }
  if (status.state === "failed" || status.state === "corrupt_db") {
    return {
      text: "$(error) Magallan: Attention",
      tooltip: status.stop_reason || status.message || "Click to inspect or repair",
      command: "magallan.openMenu",
    };
  }
  const modeLabel = status.mode === "smart" ? "Smart" : "Fast";
  return {
    text: `$(check) Magallan: ${modeLabel}`,
    tooltip: `${workspaceName} — ${status.indexed_files || 0} files indexed (${modeLabel})`,
    command: "magallan.openMenu",
  };
}

function buildStatusSectionChildren(snapshot) {
  const { runtimeMissing, workspaceName, isWatching, status } = snapshot;
  if (!workspaceName) {
    return [
      { label: "Open a project folder to inspect index", icon: "folder", command: null },
      { label: "Run System Doctor", icon: "heart", command: "magallan.runDoctor" },
    ];
  }
  if (runtimeMissing) {
    return [
      {
        label: "Runtime setup required",
        description: "Click to install",
        icon: "cloud-download",
        command: "magallan.setupRuntime",
      },
    ];
  }
  if (!status || status.state === "not_indexed") {
    return [
      {
        label: "Not indexed yet",
        description: "Click Index Workspace",
        icon: "info",
        command: "magallan.indexWorkspace",
      },
    ];
  }
  const items = [
    {
      label: "State",
      description: isWatching ? `watching (${status.state})` : status.state,
      icon: status.state === "healthy" ? "pass" : status.state === "running" ? "sync" : "warning",
      command: "magallan.showStatus",
    },
    {
      label: "Mode",
      description: `${status.mode || "fast"} (${status.storage_mode || "global"})`,
      icon: "gear",
      command: "magallan.showConfig",
    },
    {
      label: "Files",
      description: `${status.indexed_files || 0} / ${status.total_files || 0} (${Number(status.progress_pct || 0).toFixed(0)}%)`,
      icon: "file-code",
      command: "magallan.showStatus",
    },
  ];
  if (status.mode === "smart") {
    items.push({
      label: "Smart AI",
      description: `${Number(status.ai_ready_pct || 0).toFixed(0)}% embedded`,
      icon: "sparkle",
      command: null,
    });
  }
  if (status.stop_reason) {
    items.push({
      label: "Alert",
      description: status.stop_reason,
      icon: "warning",
      command: "magallan.resumeIndexing",
    });
  }
  items.push({
    label: "Backup",
    description: status.backup_valid ? "verified .bak" : status.has_backup ? "damaged .bak" : "none",
    icon: "shield",
    command: "magallan.backupIndex",
  });
  return items;
}

function buildQuickActionsChildren(snapshot) {
  const { runtimeMissing, workspaceName, isWatching, status } = snapshot;
  if (runtimeMissing) {
    return [
      { label: "Auto-Setup Local Runtime", icon: "cloud-download", command: "magallan.setupRuntime" },
    ];
  }
  if (!workspaceName) {
    return [{ label: "Run Health Check (Doctor)", icon: "heart", command: "magallan.runDoctor" }];
  }
  const actions = [
    { label: "Index Workspace (Fast / Smart)", icon: "play", command: "magallan.indexWorkspace" },
    {
      label: isWatching ? "Stop Live Watch" : "Start Live Watch",
      icon: isWatching ? "debug-stop" : "eye",
      command: "magallan.toggleWatch",
    },
    { label: "Sync Changes Now", icon: "sync", command: "magallan.syncWorkspace" },
  ];
  const state = status ? status.state : "not_indexed";
  if (state === "running") {
    actions.push({ label: "Pause Indexing", icon: "debug-pause", command: "magallan.pauseIndexing" });
  } else if (state === "paused" || state === "interrupted" || state === "failed") {
    actions.push({ label: "Resume Indexing", icon: "debug-continue", command: "magallan.resumeIndexing" });
  }
  actions.push(
    { label: "Show Full Status", icon: "pulse", command: "magallan.showStatus" },
    { label: "Run Health Check (Doctor)", icon: "heart", command: "magallan.runDoctor" },
    { label: "Ask Anything (Auto-Router)", icon: "comment-discussion", command: "magallan.searchZoom" },
    { label: "Zoom 1 — Repo Overview", icon: "map", command: "magallan.repoOverview" },
    { label: "Zoom 2 — Service Overview", icon: "folder-opened", command: "magallan.serviceZoom" },
    { label: "Zoom 3 — File Outline", icon: "list-flat", command: "magallan.outlineZoom" },
    { label: "Zoom 4 — Impact & Callers", icon: "references", command: "magallan.impactZoom" },
    { label: "Zoom 5 — Show Symbol", icon: "symbol-method", command: "magallan.showZoom" },
    { label: "Zoom 6 — Search Code", icon: "search", command: "magallan.searchCodeZoom" },
    { label: "Zoom 7 — Where (file:line)", icon: "location", command: "magallan.whereZoom" },
    { label: "Zoom 8 — Recent Changes", icon: "git-commit", command: "magallan.changesZoom" }
  );
  return actions;
}

function buildCareChildren(snapshot) {
  if (snapshot.runtimeMissing || !snapshot.workspaceName) {
    return [
      { label: "Connect AI Editor MCP (init)", icon: "plug", command: "magallan.initMcp" },
      { label: "List Indexed Workspaces", icon: "list-tree", command: "magallan.listWorkspaces" },
    ];
  }
  return [
    { label: "Connect AI Editor MCP (init)", icon: "plug", command: "magallan.initMcp" },
    { label: "Disconnect AI Editor MCP (uninit)", icon: "debug-disconnect", command: "magallan.uninitMcp" },
    { label: "List Indexed Workspaces", icon: "list-tree", command: "magallan.listWorkspaces" },
    { label: "Show Config & Hardware", icon: "gear", command: "magallan.showConfig" },
    { label: "Prune Deleted Workspaces", icon: "clear-all", command: "magallan.pruneWorkspaces" },
    { label: "Compact Index DB", icon: "archive", command: "magallan.compactIndex" },
    { label: "Backup Index (.bak)", icon: "shield", command: "magallan.backupIndex" },
    { label: "Restore / Repair Index", icon: "history", command: "magallan.restoreIndex" },
    { label: "Rebuild Index From Scratch", icon: "tools", command: "magallan.rebuildIndex" },
    { label: "Remove Stored Index", icon: "trash", command: "magallan.removeIndex" },
  ];
}

function buildSidebarSections(snapshot) {
  return [
    {
      id: "section-status",
      label: snapshot.workspaceName ? `Index Status — ${snapshot.workspaceName}` : "Index Status",
      children: buildStatusSectionChildren(snapshot),
    },
    {
      id: "section-actions",
      label: "Quick Actions & 8 Zoom Levels",
      children: buildQuickActionsChildren(snapshot),
    },
    {
      id: "section-care",
      label: "Care & Workspaces",
      children: buildCareChildren(snapshot),
    },
  ];
}

class MagallanSidebarProvider {
  constructor(vscode, getSnapshot) {
    this._vscode = vscode;
    this._getSnapshot = getSnapshot;
    this._emitter = new vscode.EventEmitter();
    this.onDidChangeTreeData = this._emitter.event;
  }

  refresh() {
    this._emitter.fire();
  }

  getTreeItem(node) {
    const isSection = Array.isArray(node.children);
    const collapsible = isSection
      ? this._vscode.TreeItemCollapsibleState.Expanded
      : this._vscode.TreeItemCollapsibleState.None;
    const item = new this._vscode.TreeItem(node.label, collapsible);
    if (node.description) {
      item.description = node.description;
    }
    if (node.icon) {
      item.iconPath = new this._vscode.ThemeIcon(node.icon);
    }
    if (node.command) {
      item.command = { command: node.command, title: node.label };
    }
    return item;
  }

  getChildren(element) {
    if (!element) {
      return buildSidebarSections(this._getSnapshot());
    }
    return element.children || [];
  }
}

module.exports = {
  MagallanSidebarProvider,
  buildSidebarSections,
  formatStatusBarState,
};
