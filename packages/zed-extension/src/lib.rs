use std::env;
use std::fs;
use std::path::Path;
use zed_extension_api::{self as zed, ContextServerId, Project, Result};

const NPM_PACKAGE_NAME: &str = "magallan-mcp";
const FALLBACK_VERSION: &str = "0.1.1";
const ENTRYPOINT_REL_PATH: &str = "node_modules/magallan-mcp/bin/magallan.js";

struct MagallanExtension;

impl MagallanExtension {
    fn resolve_server_args(worktree_root: Option<&str>, use_local: bool) -> Vec<String> {
        let mut args = vec!["serve".to_string()];
        if let Some(root) = worktree_root {
            if !root.trim().is_empty() {
                args.push("--workspace".to_string());
                args.push(root.to_string());
            }
        }
        if use_local {
            args.push("--local".to_string());
        }
        args
    }

    fn read_settings(project: &Project) -> (Option<String>, bool) {
        let Ok(settings) = zed::settings::ContextServerSettings::for_project("magallan", project)
        else {
            return (None, false);
        };
        let Some(value) = settings.settings else {
            return (None, false);
        };
        let custom_exe = value
            .get("executable_path")
            .and_then(|v| v.as_str())
            .map(|s| s.trim().to_string())
            .filter(|s| !s.is_empty());
        let use_local = value
            .get("use_local_storage")
            .and_then(|v| v.as_bool())
            .unwrap_or(false);
        (custom_exe, use_local)
    }

    fn ensure_npm_entrypoint(&self) -> Result<String> {
        let version = zed::npm_package_latest_version(NPM_PACKAGE_NAME)
            .unwrap_or_else(|_| FALLBACK_VERSION.to_string());
        let installed = zed::npm_package_installed_version(NPM_PACKAGE_NAME)?;
        if installed.as_deref() != Some(version.as_str()) {
            zed::npm_install_package(NPM_PACKAGE_NAME, &version)?;
        }
        let work_dir = env::current_dir().map_err(|e| format!("Failed reading extension dir: {e}"))?;
        let script_path = work_dir.join(ENTRYPOINT_REL_PATH);
        if !fs::metadata(&script_path).is_ok_and(|meta| meta.is_file()) {
            return Err(format!(
                "Magallan entrypoint missing at {}",
                script_path.to_string_lossy()
            ));
        }
        Ok(script_path.to_string_lossy().to_string())
    }
}

impl zed::Extension for MagallanExtension {
    fn new() -> Self {
        Self
    }

    fn context_server_command(
        &mut self,
        context_server_id: &ContextServerId,
        project: &Project,
    ) -> Result<zed::Command> {
        if context_server_id.as_ref() != "magallan" {
            return Err(format!(
                "Unsupported context server id: {}",
                context_server_id.as_ref()
            ));
        }

        let (custom_exe, use_local) = Self::read_settings(project);
        let serve_args = Self::resolve_server_args(None, use_local);

        if let Some(exe_path) = custom_exe {
            return Ok(zed::Command {
                command: exe_path,
                args: serve_args,
                env: vec![],
            });
        }

        let entrypoint = self.ensure_npm_entrypoint()?;
        let node_path = zed::node_binary_path()?;
        let mut args = vec![Path::new(&entrypoint).to_string_lossy().to_string()];
        args.extend(serve_args);

        Ok(zed::Command {
            command: node_path,
            args,
            env: vec![],
        })
    }
}

zed::register_extension!(MagallanExtension);

#[cfg(test)]
mod tests {
    use super::MagallanExtension;

    #[test]
    fn resolve_server_args_handles_workspace_and_local_flag() {
        assert_eq!(
            MagallanExtension::resolve_server_args(None, false),
            vec!["serve".to_string()]
        );
        assert_eq!(
            MagallanExtension::resolve_server_args(Some("/repo/app"), true),
            vec![
                "serve".to_string(),
                "--workspace".to_string(),
                "/repo/app".to_string(),
                "--local".to_string(),
            ]
        );
    }
}
