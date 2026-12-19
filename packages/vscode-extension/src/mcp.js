"use strict";

const { runJsonCommand } = require("./cli");

function buildMcpServeArgs(workspaceRoot, useLocal) {
  const args = ["serve", "--workspace", workspaceRoot];
  if (useLocal) {
    args.push("--local");
  }
  return args;
}

function registerNativeMcpProvider(vscode, context, getRuntimeConfig, output) {
  if (
    !vscode.lm ||
    typeof vscode.lm.registerMcpServerDefinitionProvider !== "function" ||
    typeof vscode.McpStdioServerDefinition !== "function"
  ) {
    return { supported: false, fireChanged: () => {} };
  }

  const emitter = new vscode.EventEmitter();
  context.subscriptions.push(emitter);

  const provider = {
    onDidChangeMcpServerDefinitions: emitter.event,
    provideMcpServerDefinitions: async () => {
      const config = await getRuntimeConfig();
      if (!config || !config.cmdSpec) {
        return [];
      }
      const folders = vscode.workspace.workspaceFolders || [];
      const roots = folders.length > 0 ? folders.map((f) => f.uri.fsPath) : [""];
      return roots.map((root, index) => {
        const label = root ? `Magallan (${folders[index].name})` : "Magallan";
        const args = root
          ? buildMcpServeArgs(root, config.useLocal)
          : ["serve", ...(config.useLocal ? ["--local"] : [])];
        return new vscode.McpStdioServerDefinition(
          label,
          config.cmdSpec.command,
          [...(config.cmdSpec.baseArgs || []), ...args],
          undefined,
          "0.1.1"
        );
      });
    },
  };

  try {
    context.subscriptions.push(
      vscode.lm.registerMcpServerDefinitionProvider("magallan.mcp", provider)
    );
    return {
      supported: true,
      fireChanged: () => emitter.fire(),
    };
  } catch (err) {
    if (output) {
      output.appendLine(
        `[magallan] Native vscode.lm MCP registration skipped (${err && err.message ? err.message : String(err)}); use 'Magallan: Connect AI Editor MCP (init)' instead.`
      );
    }
    return { supported: false, fireChanged: () => {} };
  }
}

async function connectEditorViaInit(cmdSpec, workspaceRoot, useLocal, output) {
  const args = ["init", "--workspace", workspaceRoot, "--json"];
  if (useLocal) {
    args.push("--local");
  }
  const result = await runJsonCommand(cmdSpec, args, { cwd: workspaceRoot });
  if (output && result.stderr) {
    output.append(result.stderr);
  }
  return result;
}

module.exports = {
  buildMcpServeArgs,
  connectEditorViaInit,
  registerNativeMcpProvider,
};
