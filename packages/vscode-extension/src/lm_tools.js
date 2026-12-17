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

function registerLanguageModelTools(vscode, context, ctx) {
  const { output } = ctx;
  const resolveRootAndArgs = async (subArgs, cancellationToken) => {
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
    const localFlags = ctx.getUseLocal() ? ["--local"] : [];
    const fullArgs = [...subArgs, "--workspace", folder.uri.fsPath, ...localFlags];
    if (output) {
      output.appendLine(`\n[magallan:ai-tool] > ${cmdSpec.command} ${fullArgs.join(" ")}`);
    }
    const res = await runTextCommand(cmdSpec, fullArgs, {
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

  const r1 = registerSingleTool(
    vscode,
    context,
    "magallan_index",
    async (input, token) => {
      const mode = input && input.mode === "smart" ? "smart" : "fast";
      const out = await resolveRootAndArgs(["index", "--mode", mode, "--yes"], token);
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
