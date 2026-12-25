import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch


ROOT = Path(__file__).resolve().parents[1]
SCRIPT = ROOT / "scripts" / "resolve-roles.sh"
DEFAULTS = ROOT / "config" / "roles.default.json"
sys.path.insert(0, str(ROOT / "scripts" / "lib"))
import resolve_roles
from resolve_roles import ConfigError, load, resolve, summary_text


class ResolveRolesTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.tmp = Path(temp.name).resolve()
        self.repo = self.tmp / "repo"
        (self.repo / ".git").mkdir(parents=True)
        self.project = self.repo / ".agents" / "agy-fleet" / "roles.json"
        self.user = self.tmp / "user" / "roles.json"
        self.default = self.tmp / "defaults.json"
        self.env = {**os.environ, "AGY_FLEET_DEFAULT_CONFIG": str(self.default),
                    "AGY_FLEET_USER_CONFIG_DIR": str(self.user.parent)}
        self.write(self.default, {"worker": "google/original", "worker-tool": self.cli()})

    @staticmethod
    def cli(**overrides):
        return {"provider": "openai", "binary": "tool", "args": [], "outerModel": "host-low", **overrides}

    @staticmethod
    def write(path, value):
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps(value), encoding="utf-8")

    def bindings(self, cwd=None):
        with patch.dict(os.environ, self.env, clear=True):
            return load(cwd if cwd is not None else self.repo)

    def invoke(self, *args, script=SCRIPT, pass_cwd=True):
        cwd_args = ["--cwd", str(self.repo)] if pass_cwd else []
        return subprocess.run([str(script), *cwd_args, *args], cwd=self.tmp,
                              env=self.env, text=True, capture_output=True)

    def test_shipped_defaults_and_static_assets(self):
        self.env.pop("AGY_FLEET_DEFAULT_CONFIG")
        self.env.pop("AGY_FLEET_USER_CONFIG_DIR")
        self.env["HOME"] = str(self.tmp / "unused-home")
        bindings = self.bindings()
        native = {
            "scout": "google/gemini-helium-medium", "plan": "google/gemini-4-neon-xhigh",
            "worker": "google/gemini-helium-high", "reviewer": "google/gemini-4-neon-xhigh",
            "monitor": "google/gemini-helium-low", "reviewer-claude": "anthropic/claude-opus-5-5-high",
        }
        self.assertEqual(set(bindings), set(native) | {"worker-codex", "reviewer-codex"})
        for role, binding in native.items():
            with self.subTest(role=role):
                provider, model = binding.split("/")
                base = role.split("-")[0]
                asset = ({"skill": "swarm_monitor"} if base == "monitor" else
                         {"promptPath": str(ROOT / "agents" / f"{base}.md")})
                self.assertEqual(bindings[role], binding)
                self.assertEqual(resolve(bindings, role), {"id": role, "mode": "native", "model": model,
                                 "provider": provider, "readonly": base != "worker", **asset})
                if base != "monitor":
                    self.assertTrue(Path(asset["promptPath"]).is_file())
        for role, sandbox, model in (("worker-codex", "workspace-write", "gpt-6.2-sol"),
                                     ("reviewer-codex", "read-only", "gpt-6.2-astra")):
            self.assertEqual(bindings[role]["binary"], "codex")
            self.assertIn(sandbox, bindings[role]["args"])
            self.assertIn(model, bindings[role]["args"])
            self.assertEqual(resolve(bindings, role)["readonly"], sandbox == "read-only")
        self.assertEqual(self.invoke("validate").returncode, 0)
        self.assertTrue(DEFAULTS.is_file())

    def test_layer_replacement_and_raw_cli_contract(self):
        self.write(self.default, {"worker": "google/default", "worker-tool": self.cli(env={"TOKEN": "old"})})
        tool = self.cli(binary="{pluginRoot}/scripts/tool", args=["--cwd", "{workdir}", ""],
                        promptInput="arg", promptPrefixArgs=["--prompt"], nonGitArgs=[],
                        extraDirArgs=["--add-dir", "{dir}"], timeoutSeconds=7,
                        preflight={"command": ["{binary}", "status"], "outputContains": "ok",
                                   "env": {"TOKEN": "new"}, "timeoutSeconds": 2})
        self.write(self.user, {"worker": "google/user", "worker-tool": tool})
        self.write(self.project, {"worker": "anthropic/project", "plan-fast": "google/model.v1:high"})
        bindings = self.bindings()
        self.assertEqual(bindings, {"worker": "anthropic/project", "worker-tool": tool,
                                    "plan-fast": "google/model.v1:high"})
        self.assertEqual(resolve(bindings, "worker-tool"), {
            "id": "worker-tool", "mode": "cli", "model": "host-low", "provider": "openai",
            "readonly": False, "promptPath": str(ROOT / "agents" / "worker.md"),
        })
        self.assertEqual(resolve(bindings, "plan-fast")["promptPath"], str(ROOT / "agents" / "plan.md"))
        self.write(self.user, {"worker-tool": "local/new-model"})
        self.assertEqual(resolve(self.bindings(), "worker-tool")["mode"], "native")

    def test_null_disables_and_summary_has_only_base_roles(self):
        self.write(self.user, {"worker-tool": None, "reviewer-tool": self.cli(env={"TOKEN": "private"}),
                               "plan": "google/plan"})
        self.write(self.project, {"worker": None, "scout": "google/fast", "scout-fast": "google/variant"})
        bindings = self.bindings()
        self.assertNotIn("worker", bindings)
        self.assertNotIn("worker-tool", bindings)
        self.assertIn("reviewer-tool", bindings)
        with self.assertRaisesRegex(ConfigError, "missing or disabled"):
            resolve(bindings, "worker")
        expected = ("- scout: google/fast\n- plan: google/plan\n- worker: missing or disabled\n"
                    "- reviewer: missing or disabled\n- monitor: missing or disabled\n")
        self.assertEqual(summary_text(bindings), expected)
        for args in (("summary",), ("summary", "--format", "text")):
            result = self.invoke(*args)
            self.assertEqual((result.returncode, result.stdout, result.stderr), (0, expected, ""))

    def test_project_may_not_supply_commands_prompts_or_override_cli(self):
        fake_prompt = self.project.parent / "agents" / "worker.md"
        fake_prompt.parent.mkdir(parents=True)
        fake_prompt.write_text("not a trusted prompt", encoding="utf-8")
        self.write(self.project, {"worker": "google/project"})
        self.assertEqual(resolve(self.bindings(), "worker")["promptPath"], str(ROOT / "agents" / "worker.md"))
        for value, error in (({"worker-other": self.cli(binary="do-not-leak")}, "only Native"),
                             ({"scout": {"prompt": "do-not-leak"}}, "only Native"),
                             ({"worker-tool": "google/replacement"}, "cannot override"),
                             ({"worker-tool": None}, "cannot override")):
            with self.subTest(error=error, role=next(iter(value))):
                self.write(self.project, value)
                result = self.invoke("validate")
                self.assertEqual((result.returncode, result.stdout), (1, ""))
                self.assertIn(str(self.project), result.stderr)
                self.assertIn(error, result.stderr)
                self.assertNotIn("do-not-leak", result.stderr)

    def test_project_symlink_cannot_read_outside_root(self):
        self.write(self.user, {"scout": "google/would-leak"})
        self.project.parent.mkdir(parents=True)
        self.project.symlink_to(self.user)
        with self.assertRaisesRegex(ConfigError, "project config must stay within the repository"):
            self.bindings()

    def test_config_symlink_within_project_is_supported(self):
        target = self.repo / "project-roles.json"
        self.write(target, {"worker": "google/from-link"})
        self.project.parent.mkdir(parents=True)
        self.project.symlink_to(target)
        self.assertEqual(self.bindings()["worker"], "google/from-link")

    def test_config_open_rejects_symlink_swaps_after_resolution(self):
        outside_file = self.tmp / "outside" / self.project.name
        self.write(outside_file, {"worker": "google/outside"})
        original_open = os.open
        for swap_parent in (False, True):
            with self.subTest(swap_parent=swap_parent):
                self.write(self.project, {"worker": "google/inside"})
                victim = self.project.parent if swap_parent else self.project
                link_target = outside_file.parent if swap_parent else outside_file
                saved = victim.with_name(victim.name + ".original")

                def swap_on_open(name, flags, *args, **kwargs):
                    if name == victim.name:
                        victim.rename(saved)
                        victim.symlink_to(link_target, target_is_directory=swap_parent)
                    return original_open(name, flags, *args, **kwargs)

                with patch.object(resolve_roles.os, "open", side_effect=swap_on_open):
                    with self.assertRaisesRegex(ConfigError, "cannot read config"):
                        self.bindings()
                self.assertTrue(victim.is_symlink(), "swap did not occur")
                victim.unlink()
                saved.rename(victim)

    def test_config_fifo_is_opened_nonblocking_and_rejected(self):
        self.project.parent.mkdir(parents=True)
        os.mkfifo(self.project)
        original_open = os.open

        def check_nonblocking(name, flags, *args, **kwargs):
            if name == self.project.name:
                self.assertTrue(flags & os.O_NONBLOCK, "opening a FIFO would hang")
            return original_open(name, flags, *args, **kwargs)

        with patch.object(resolve_roles.os, "open", side_effect=check_nonblocking):
            with self.assertRaisesRegex(ConfigError, "readable regular file"):
                self.bindings()

    def test_worktree_root_and_non_git_scope(self):
        (self.repo / ".git").rmdir()
        (self.repo / ".git").write_text("gitdir: ../metadata\n", encoding="utf-8")
        nested = self.repo / "nested"
        self.write(self.project, {"worker": "google/root"})
        self.write(nested / ".agents" / "agy-fleet" / "roles.json", {"worker": "google/nested"})
        alias = self.tmp / "alias"
        alias.symlink_to(nested, target_is_directory=True)
        self.assertEqual(self.bindings(str(alias))["worker"], "google/root")
        (nested / ".git").mkdir()
        self.assertEqual(self.bindings(alias)["worker"], "google/nested")
        with self.assertRaisesRegex(ConfigError, "existing accessible directory"):
            self.bindings(self.project)
        outside = self.tmp / "not-a-repo" / "nested"
        self.write(outside.parent / ".agents" / "agy-fleet" / "roles.json", {"worker": "google/ignored"})
        outside.mkdir()
        self.assertEqual(self.bindings(outside)["worker"], "google/original")
        self.assertEqual(self.bindings(outside.parent)["worker"], "google/ignored")

    def test_legacy_documents_report_migration_without_rewriting(self):
        for path, legacy in ((self.default, {"schemaVersion": 2, "roles": {}}),
                             (self.user, {"roles": {"worker": {"mode": "cli", "binary": "secret"}}}),
                             (self.project, {"schemaVersion": 1, "slots": {}})):
            with self.subTest(path=path):
                raw = json.dumps(legacy)
                original = path.read_text(encoding="utf-8") if path.exists() else None
                self.write(path, legacy)
                result = self.invoke("summary")
                self.assertEqual((result.returncode, result.stdout), (1, ""))
                self.assertIn(str(path), result.stderr)
                self.assertIn("migrate to flat role bindings", result.stderr)
                self.assertNotIn("secret", result.stderr)
                self.assertEqual(path.read_text(encoding="utf-8"), raw)
                if original is None:
                    path.unlink()
                else:
                    path.write_text(original, encoding="utf-8")

    def test_invalid_json_duplicate_keys_and_invalid_bindings(self):
        cases = (
            ('{"worker":"google/a","worker":"google/b"}', "duplicate"),
            ('{"worker-tool":{"env":{"SECRET_KEY":1,"SECRET_KEY":2}}}', "duplicate"),
            ('{"worker": [}', "invalid JSON at line"),
            ('{"worker": NaN}', "invalid JSON constant"),
            ('[]', "expected a JSON object"),
            ('{"SECRET_KEY":"a/b"}', "invalid role ID"),
            ('{"worker":"not-a-model"}', "provider/host-model-id"),
            ('{"worker":"x/y; echo hidden"}', "provider/host-model-id"),
            ('{"worker":"x/y/z"}', "provider/host-model-id"),
            ('{"worker":false}', "migrate to flat role bindings"),
            (json.dumps({"plan-tool": self.cli()}), "CLI objects require"),
        )
        self.user.parent.mkdir(parents=True)
        for raw, error in cases:
            with self.subTest(raw=raw):
                self.user.write_text(raw, encoding="utf-8")
                with self.assertRaises(ConfigError) as caught:
                    self.bindings()
                diagnostic = str(caught.exception)
                self.assertIn(str(self.user), diagnostic)
                self.assertIn(error, diagnostic)
                self.assertNotIn("SECRET_KEY", diagnostic)
                self.assertNotIn("hidden", diagnostic)

    def test_cli_fields_are_validated_without_echoing_values(self):
        no_binary = self.cli()
        del no_binary["binary"]
        cases = (
            (no_binary, ".binary"),
            (self.cli(profile="secret"), "unsupported CLI field"),
            (self.cli(fallbackBinaries=["secret"]), "unsupported CLI field"),
            (self.cli(provider="secret bad"), ".provider"),
            (self.cli(outerModel=None), ".outerModel"),
            (self.cli(binary="\0secret"), ".binary"),
            (self.cli(args="secret"), ".args"),
            (self.cli(nonGitArgs=[False]), ".nonGitArgs"),
            (self.cli(extraDirArgs=None), ".extraDirArgs"),
            (self.cli(promptInput="secret"), ".promptInput"),
            (self.cli(promptInput="arg", stdinArg="secret"), ".stdinArg"),
            (self.cli(promptPrefixArgs=["secret"]), ".promptPrefixArgs"),
            (self.cli(env={"secret=": "value"}), ".env"),
            (self.cli(timeoutSeconds=True), ".timeoutSeconds"),
            (self.cli(timeoutSeconds=0), ".timeoutSeconds"),
            (self.cli(preflight={}), ".preflight.command"),
            (self.cli(preflight={"command": ["", "secret"]}), ".preflight.command"),
            (self.cli(preflight={"command": ["tool"], "outputContains": False}), ".preflight.outputContains"),
            (self.cli(preflight={"command": ["tool"], "env": {"VAR": 1}}), ".preflight.env"),
            (self.cli(preflight={"command": ["tool"], "timeoutSeconds": -1}), ".preflight.timeoutSeconds"),
            (self.cli(preflight={"command": ["tool"], "secret": "secret"}), ".preflight: unsupported"),
        )
        for config, error in cases:
            with self.subTest(config=config):
                self.write(self.user, {"worker-tool": config})
                with self.assertRaises(ConfigError) as caught:
                    self.bindings()
                diagnostic = str(caught.exception)
                self.assertIn(f"{self.user}: $.worker-tool", diagnostic)
                self.assertIn(error, diagnostic)
                self.assertNotIn("secret", diagnostic)

    def test_invalid_optional_files_do_not_fall_through(self):
        self.project.mkdir(parents=True)
        with self.assertRaisesRegex(ConfigError, "regular file"):
            self.bindings()
        self.project.rmdir()
        self.project.symlink_to(self.tmp / "missing")
        with self.assertRaisesRegex(ConfigError, "cannot read config"):
            self.bindings()
        self.project.unlink()
        self.write(self.project, {})
        self.project.chmod(0)
        with self.assertRaisesRegex(ConfigError, "readable regular file"):
            self.bindings()
        self.default.unlink()
        with self.assertRaisesRegex(ConfigError, "required config file is missing"):
            self.bindings()

    def test_shell_resolver_contract_and_no_legacy_switches(self):
        result = self.invoke("validate")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(json.loads(result.stdout), {"ok": True})
        for role in ("worker", "worker-tool"):
            result = self.invoke("role", role)
            self.assertEqual(result.returncode, 0, result.stderr)
            self.assertEqual(json.loads(result.stdout), resolve(self.bindings(), role))
        self.assertEqual(self.invoke("role", "worker-missing").returncode, 3)
        self.assertEqual(self.invoke("role", "custom").returncode, 1)
        for args in (("--allow-project-cli", "validate"), ("--no-user-config", "validate"),
                     ("--project-config-dir", str(self.tmp), "validate"), ("--cw", str(self.repo), "validate"),
                     ("summary", "--format", "json"), ("summary", "--form", "text"), ("dump",),
                     ("slot", "implement"), ("review", "council"), ("cli-roles",), ("role",)):
            self.assertEqual(self.invoke(*args, pass_cwd=False).returncode, 2, args)

    def test_council_check_resolves_metadata_without_running_cli_or_preflight(self):
        role_ids = ("reviewer", "reviewer-claude", "reviewer-codex")
        self.write(self.user, {
            "reviewer": "google/gemini", "reviewer-claude": "anthropic/claude",
            "reviewer-codex": self.cli(outerModel="gemini", binary="secret-binary", args=["secret-arg"],
                                       env={"TOKEN": "secret-env"}, preflight={"command": ["secret-preflight"]}),
        })
        result = self.invoke("council-check", *role_ids)
        self.assertEqual((result.returncode, result.stderr), (0, ""))
        bindings = self.bindings()
        self.assertEqual(json.loads(result.stdout), {
            "ok": True, "roles": [resolve(bindings, role) for role in role_ids],
            "preflightRequired": ["reviewer-codex"],
        })
        self.assertNotIn("secret", result.stdout)

    def test_council_check_reports_provider_collisions_and_missing_roles(self):
        self.write(self.default, {
            "reviewer": "OpenAI/native-a", "reviewer-claude": "anthropic/native-b",
            "reviewer-disabled": "google/native-c", "reviewer-codex": self.cli(),
        })
        self.write(self.project, {"reviewer-disabled": None})
        cases = (
            (("reviewer", "reviewer-claude", "reviewer-codex"), 1, ("provider openai duplicates member 1",)),
            (("reviewer", "reviewer", "reviewer-claude"), 1, ("provider OpenAI duplicates member 1",)),
            (("reviewer", "reviewer-absent", "reviewer-disabled"), 3,
             ("role reviewer-absent is missing or disabled", "role reviewer-disabled is missing or disabled")),
            (("reviewer", "reviewer-disabled", "reviewer-codex"), 1,
             ("role reviewer-disabled is missing or disabled", "provider openai duplicates member 1")),
            (("scout", "reviewer", "reviewer-claude"), 1, ("member 1: expected a reviewer",)),
            (("reviewer", "arbitrary-private-value", "reviewer-claude"), 1, ("member 2: expected a reviewer",)),
            (("reviewer", "reviewer-claude"), 2, ("usage:",)),
            (("reviewer", "reviewer-claude", "reviewer-codex", "reviewer-extra"), 2, ("usage:",)),
        )
        for role_ids, code, diagnostics in cases:
            with self.subTest(role_ids=role_ids):
                result = self.invoke("council-check", *role_ids)
                self.assertEqual((result.returncode, result.stdout), (code, ""), result.stderr)
                for diagnostic in diagnostics:
                    self.assertIn(diagnostic, result.stderr)
                self.assertNotIn("arbitrary-private-value", result.stderr)

    def test_wrapper_locates_plugin_through_symlinks(self):
        intermediate = self.tmp / "middle"
        intermediate.symlink_to(os.path.relpath(SCRIPT, self.tmp))
        launcher = self.tmp / "launch"
        launcher.symlink_to(intermediate.name)
        result = self.invoke("role", "worker", script=launcher)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(json.loads(result.stdout)["promptPath"], str(ROOT / "agents" / "worker.md"))

    def test_wrapper_rejects_relative_path_entries(self):
        relbin = self.tmp / "relbin"
        relbin.mkdir()
        for target in (self.tmp / "python3", relbin / "python3"):
            target.write_text("#!/bin/bash\nexit 97\n", encoding="utf-8")
            target.chmod(0o755)
        for path_value in ("relbin", ":.:relbin"):
            with self.subTest(PATH=path_value):
                env = {**self.env, "PATH": path_value}
                result = subprocess.run([str(SCRIPT), "--cwd", str(self.repo), "validate"],
                                        cwd=self.tmp, env=env, text=True, capture_output=True)
                self.assertEqual(result.returncode, 127, (result.stdout, result.stderr))
                self.assertIn("Python 3.9 or newer is required", result.stderr)

    def test_readonly_reviewer_rejects_extra_dir_and_write_flags(self):
        bad_configs = (
            (self.cli(extraDirArgs=["--add-dir", "{dir}"]), ".extraDirArgs"),
            (self.cli(extraDirArgs=[]), ".extraDirArgs"),
            (self.cli(args=["exec", "-s", "workspace-write"]), ".args"),
            (self.cli(args=["exec", "-s", "Workspace-Write"]), ".args"),
            (self.cli(args=["exec", "--sandbox", "danger-full-access"]), ".args"),
            (self.cli(args=["exec", "--sandbox=workspace-write"]), ".args"),
            (self.cli(args=["exec", "-s=danger-full-access"]), ".args"),
            (self.cli(args=["exec", "-sworkspace-write"]), ".args"),
            (self.cli(args=["exec", "--dangerously-bypass-approvals-and-sandbox"]), ".args"),
            (self.cli(args=["exec", "--full-auto"]), ".args"),
            (self.cli(args=["exec", "--dangerously-skip-permissions"]), ".args"),
            (self.cli(nonGitArgs=["--full-auto"]), ".nonGitArgs"),
            (self.cli(promptInput="arg", promptPrefixArgs=["--sandbox=workspace-write"]), ".promptPrefixArgs"),
            (self.cli(stdinArg="--full-auto"), ".stdinArg"),
            (self.cli(args=["exec", "-s"], nonGitArgs=["workspace-write"]), ".args"),
            (self.cli(args=["exec", "-s"], stdinArg="workspace-write"), ".args"),
            (self.cli(args=["exec", "-s"], promptInput="arg", promptPrefixArgs=["danger-full-access"]), ".args"),
            (self.cli(preflight={"command": ["codex", "exec", "-s", "workspace-write"]}), ".preflight.command"),
            (self.cli(preflight={"command": ["codex", "--full-auto"]}), ".preflight.command"),
        )
        for config, expected_field in bad_configs:
            with self.subTest(config=config):
                self.write(self.user, {"reviewer-custom": config})
                with self.assertRaises(ConfigError) as caught:
                    self.bindings()
                diagnostic = str(caught.exception)
                self.assertIn(f"$.reviewer-custom{expected_field}", diagnostic)
                self.assertIn("readonly reviewer roles", diagnostic)

        # Safe readonly args, cross-field literal args after "--", default sh -c preflight, and worker write args remain valid.
        self.write(self.user, {
            "reviewer-safe": self.cli(args=["exec", "-s", "read-only", "--"], nonGitArgs=["-s", "workspace-write"], stdinArg="--full-auto"),
            "reviewer-eq": self.cli(
                args=["exec", "--sandbox=read-only", "--"],
                promptInput="arg",
                promptPrefixArgs=["--sandbox=workspace-write"],
                preflight={"command": ["sh", "-c", "codex login status", "_", "{binary}"]},
            ),
            "reviewer-preflight-literal": self.cli(preflight={"command": ["codex", "--", "-s", "workspace-write"]}),
            "worker-write": self.cli(args=["exec", "-s", "workspace-write"], extraDirArgs=["--add-dir", "{dir}"]),
        })
        bindings = self.bindings()
        self.assertTrue(resolve(bindings, "reviewer-safe")["readonly"])
        self.assertTrue(resolve(bindings, "reviewer-eq")["readonly"])
        self.assertTrue(resolve(bindings, "reviewer-preflight-literal")["readonly"])
        self.assertFalse(resolve(bindings, "worker-write")["readonly"])

    def test_readonly_reviewer_rejects_write_sandbox_config_overrides(self):
        bad_configs = (
            (self.cli(args=["-c", "sandbox_mode=workspace-write"]), ".args"),
            (self.cli(args=["-c", "sandbox_mode=Workspace-Write"]), ".args"),
            (self.cli(args=["-c", "sandbox_mode=custom"]), ".args"),
            (self.cli(args=["-c", "sandbox_mode="]), ".args"),
            (self.cli(args=["--config", 'sandbox_mode = "danger-full-access"']), ".args"),
            (self.cli(args=["-c=sandbox_mode='workspace-write'"]), ".args"),
            (self.cli(args=['-csandbox_mode="""workspace-write"""']), ".args"),
            (self.cli(args=['--config="sandbox_mode" = "workspace-write" # comment']), ".args"),
            (self.cli(args=[r'-c=sandbox_mode="workspace\u002dwrite"']), ".args"),
            (self.cli(args=["-c"], nonGitArgs=["sandbox_mode=workspace-write"]), ".args"),
            (self.cli(args=["--config"], stdinArg="sandbox_mode=danger-full-access"), ".args"),
            (self.cli(nonGitArgs=["--config=sandbox_mode=workspace-write"]), ".nonGitArgs"),
            (self.cli(promptInput="arg", promptPrefixArgs=["-csandbox_mode=workspace-write"]), ".promptPrefixArgs"),
            (self.cli(preflight={"command": ["codex", "-c", "sandbox_mode=workspace-write"]}), ".preflight.command"),
        )
        for config, field in bad_configs:
            with self.subTest(config=config):
                self.write(self.user, {"reviewer-custom": config})
                with self.assertRaises(ConfigError) as caught:
                    self.bindings()
                diagnostic = str(caught.exception)
                self.assertIn(f"$.reviewer-custom{field}", diagnostic)
                self.assertIn("write sandbox modes", diagnostic)
                self.assertNotIn("workspace-write", diagnostic)
                self.assertNotIn("danger-full-access", diagnostic)

    def test_readonly_reviewer_accepts_readonly_config_overrides_and_literals(self):
        self.write(self.user, {
            "reviewer-readonly": self.cli(args=["exec", "-c", "sandbox_mode=read-only",
                                               "-c", 'sandbox_mode="read-only"',
                                               '--config=sandbox_mode="read-only"', "-csandbox_mode='read-only'",
                                               "--config", 'some_other_key="danger-full-access"']),
            "reviewer-literal": self.cli(args=["exec", "--"], nonGitArgs=["-c", "sandbox_mode=workspace-write"],
                                         stdinArg="--config=sandbox_mode=danger-full-access",
                                         preflight={"command": ["sh", "-c", "codex login status"]}),
            "worker-write": self.cli(args=["exec", "--config=sandbox_mode=workspace-write"]),
        })
        bindings = self.bindings()
        self.assertTrue(resolve(bindings, "reviewer-readonly")["readonly"])
        self.assertTrue(resolve(bindings, "reviewer-literal")["readonly"])
        self.assertFalse(resolve(bindings, "worker-write")["readonly"])

    def test_load_accepts_optional_default_config_with_env_precedence(self):
        alt_default = self.tmp / "alt-default.json"
        self.write(alt_default, {"scout": "google/from-arg"})
        env_no_default = {k: v for k, v in self.env.items() if k != "AGY_FLEET_DEFAULT_CONFIG"}
        with patch.dict(os.environ, env_no_default, clear=True):
            self.assertEqual(load(self.repo, default_config=alt_default)["scout"], "google/from-arg")
        with patch.dict(os.environ, self.env, clear=True):
            self.assertEqual(load(self.repo, default_config=alt_default)["worker"], "google/original")

    def test_resolve_rejects_missing_static_agent_prompt(self):
        bindings = self.bindings()
        empty_plugin = self.tmp / "empty-plugin"
        empty_plugin.mkdir()
        with patch.object(resolve_roles, "PLUGIN_ROOT", empty_plugin):
            with self.assertRaisesRegex(ConfigError, "static agent prompt is missing or inaccessible"):
                resolve(bindings, "worker")


if __name__ == "__main__":
    unittest.main()
