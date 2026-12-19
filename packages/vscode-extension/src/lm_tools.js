"use strict";

const { runTextCommand } = require("./cli");
const { connectEditorViaInit } = require("./mcp");
const { pickWorkspaceFolder } = require("./actions");

function textToolResult(vscode, text) {
  if (
    typeof vscode.LanguageModelToolResult === "function" &&
    typeof vscode.LanguageModelTextPart === "function"
  ) {
    return new vscode.LanguageModelToolResult([new vscode.LanguageModelTextPart(text)]);
  }
  return { content: [{ value: text }] };
}

function registerSingleTool(vscode, context, name, invokeFn, output) {
  if (!vscode.lm || typeof vscode.lm.registerTool !== "function") {
    return false;
  }
  try {
    context.subscriptions.push(
      vscode.lm.registerTool(name, {
        invoke: async (options, token) => {
          const text = await invokeFn(options?.input || {}, token);
          return textToolResult(vscode, text);
        },
      })
    );
    return true;
  } catch (err) {
    if (output) {
      output.appendLine(
        `[magallan] Tool '${name}' skipped (${err && err.message ? err.message : String(err)}).`
      );
    }
    return false;
  }
}

async function promptForIndexApproval(vscode, folderName, requestedMode) {
  const buttons =
    requestedMode === "smart"
      ? ["Index Smart (Local AI)", "Index Fast"]
      : ["Index Fast", "Index Smart (Local AI)"];
  const picked = await vscode.window.showInformationMessage(
    `Magallan: AI wants to index "${folderName}" (suggested: ${requestedMode} mode). Choose how to proceed:`,
    { modal: true },
    ...buttons
  );
  if (!picked) {
    return null;
  }
  return picked.startsWith("Index Smart") ? "smart" : "fast";
}

function registerLanguageModelTools(vscode, context, ctx) {
  const { output } = ctx;
  const runText = ctx.runTextCommand || runTextCommand;

  const resolveContext = async () => {
    const cmdSpec = ctx.getCmdSpec();
    if (!cmdSpec) {
      return {
        ok: false,
        text: "Magallan runtime is not installed yet. Run 'Magallan: Auto-Setup Local Runtime' first.",
      };
    }
    const folder = await pickWorkspaceFolder(vscode);
    if (!folder) {
      return { ok: false, text: "No workspace folder is open." };
    }
    return { ok: true, cmdSpec, folder };
  };

  const runInTarget = async (target, subArgs, cancellationToken) => {
    const { cmdSpec, folder } = target;
    const localFlags = ctx.getUseLocal() ? ["--local"] : [];
    const fullArgs = [...subArgs, "--workspace", folder.uri.fsPath, ...localFlags];
    if (output) {
      output.appendLine(`\n[magallan:ai-tool] > ${cmdSpec.command} ${fullArgs.join(" ")}`);
    }
    const res = await runText(cmdSpec, fullArgs, {
      cwd: folder.uri.fsPath,
      cancellationToken,
      onOutput: (chunk) => {
        if (output) {
          output.append(chunk);
        }
      },
    });
    const combined = [(res.stdout || "").trim(), (res.stderr || "").trim()]
      .filter(Boolean)
      .join("\n\n");
    return {
      ok: res.exitCode === 0,
      cmdSpec,
      folder,
      text: combined || `Exited with status ${res.exitCode}.`,
    };
  };

  const resolveRootAndArgs = async (subArgs, cancellationToken) => {
    const target = await resolveContext();
    if (!target.ok) {
      return target;
    }
    return runInTarget(target, subArgs, cancellationToken);
  };

  const r1 = registerSingleTool(
    vscode,
    context,
    "magallan_index",
    async (input, token) => {
      const target = await resolveContext();
      if (!target.ok) {
        return target.text;
      }
      const requestedMode = input && input.mode === "smart" ? "smart" : "fast";
      const approved = await promptForIndexApproval(vscode, target.folder.name, requestedMode);
      if (!approved) {
        return "Indexing was cancelled or not approved by the user. Do NOT re-run indexing without user permission.";
      }
      const out = await runInTarget(target, ["index", "--mode", approved, "--yes"], token);
      if (out.ok && out.cmdSpec && out.folder) {
        await connectEditorViaInit(out.cmdSpec, out.folder.uri.fsPath, ctx.getUseLocal(), output);
        await ctx.refreshAll();
        ctx.notifyMcpChanged();
      }
      return out.text;
    },
    output
  );

  const r2 = registerSingleTool(
    vscode,
    context,
    "magallan_status",
    async (_input, token) => (await resolveRootAndArgs(["status"], token)).text,
    output
  );

  const r3 = registerSingleTool(
    vscode,
    context,
    "magallan_doctor",
    async (_input, token) => (await resolveRootAndArgs(["doctor"], token)).text,
    output
  );

  const r4 = registerSingleTool(
    vscode,
    context,
    "magallan_query",
    async (input, token) => {
      const query = input && typeof input.query === "string" ? input.query.trim() : "";
      if (!query) {
        return "Provide a non-empty query string (e.g. 'overview', 'who calls login', 'what changed').";
      }
      return (await resolveRootAndArgs([query], token)).text;
    },
    output
  );

  return r1 || r2 || r3 || r4;
}

module.exports = {
  registerLanguageModelTools,
  textToolResult,
};
