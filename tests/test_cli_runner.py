import base64
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import time
import unittest
from unittest.mock import patch


ROOT = Path(__file__).resolve().parents[1]
RESOLVER = ROOT / "scripts" / "resolve-roles.sh"
PREFLIGHT = ROOT / "scripts" / "preflight-cli.sh"
RUNNER = ROOT / "scripts" / "run-cli.sh"
sys.path.insert(0, str(ROOT / "scripts" / "lib"))
import run_cli
MARKER = "--- AGY_FLEET_CLI_RESULT_JSON ---"
WORKER = "worker-stub"
REVIEWER = "reviewer-stub"


class CliRunnerTest(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.base = Path(temp.name).resolve()
        self.home = self.base / "home"
        self.bin = self.base / "bin"
        self.workdir = self.base / "workspace with spaces"
        self.user_config = self.home / ".gemini" / "config" / "agy-fleet" / "roles.json"
        self.project_config = self.workdir / ".agents" / "agy-fleet" / "roles.json"
        for directory in (self.home, self.bin, self.workdir):
            directory.mkdir()
        for tool in ("git", "readlink", "sh", "sleep"):
            resolved = shutil.which(tool)
            if resolved:
                (self.bin / tool).symlink_to(resolved)
        (self.bin / "python3").symlink_to(sys.executable)
        self.env = {
            "PATH": str(self.bin),
            "HOME": str(self.home),
            "AGY_FLEET_USER_CONFIG_DIR": str(self.user_config.parent),
        }
        self.configure(**{WORKER: self.cli(), REVIEWER: self.cli()})

    def cli(self, **fields):
        return {"provider": "openai", "binary": "fleet-test-stub", "args": [], "outerModel": "gemini-4-hydrogen-low", **fields}

    def write(self, path, text):
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text, encoding="utf-8")

    def configure(self, **roles):
        self.write(self.user_config, json.dumps(roles))

    def stub(self, body, path=None):
        path = self.bin / "fleet-test-stub" if path is None else path
        self.write(path, "#!/bin/bash\n" + body)
        path.chmod(0o755)
        return path

    def invoke(self, wrapper, role=WORKER, *args, stdin="hello\n", env=None, cwd_value=None):
        cwd_value = self.workdir if cwd_value is None else cwd_value
        return subprocess.run(
            [str(wrapper), "--cwd", str(cwd_value), "--role", role, *map(str, args)],
            cwd=self.base,
            env=self.env if env is None else env,
            input=stdin,
            capture_output=True,
            text=True,
            timeout=12,
        )

    def result(self, proc, status):
        self.assertEqual(proc.returncode, status, (proc.stdout, proc.stderr))
        parts = proc.stdout.rsplit(f"{MARKER}\n", 1)
        self.assertEqual(len(parts), 2, proc.stdout)
        body, trailer = parts
        self.assertEqual(len(trailer.splitlines()), 1, trailer)
        payload = json.loads(trailer)
        self.assertEqual(set(payload), {
            "role", "binary", "exitCode", "timedOut", "durationMs", "emptyOutput", "workdir", "provider",
        })
        return body, payload

    def test_single_role_only_and_missing_disabled_native_errors(self):
        self.stub("exit 98\n")
        self.configure(**{WORKER: self.cli(), "reviewer": None, REVIEWER: self.cli()})
        for wrapper in (PREFLIGHT, RUNNER):
            for flag in ("--all", "--review", "--profile", "--allow-project-cli"):
                with self.subTest(wrapper=wrapper.name, flag=flag):
                    self.assertEqual(self.invoke(wrapper, WORKER, flag).returncode, 2)
            self.assertEqual(self.invoke(wrapper, WORKER, "--role", REVIEWER).returncode, 2)
            for role in ("reviewer", "reviewer-missing"):
                proc = self.invoke(wrapper, role)
                self.assertEqual(proc.returncode, 3, proc.stderr)
                self.assertIn("missing or disabled", proc.stderr)
                self.assertEqual(proc.stdout, "")
            native = self.invoke(wrapper, "worker")
            self.assertEqual(native.returncode, 1, native.stderr)
            self.assertIn("native", native.stderr)

    def test_missing_binary_and_trusted_explicit_user_path(self):
        for wrapper in (PREFLIGHT, RUNNER):
            missing = self.invoke(wrapper)
            self.assertEqual(missing.returncode, 127, missing.stderr)
            self.assertIn("no executable binary found", missing.stderr)
        tool = self.stub("printf 'custom tool\\n'\n", self.home / "custom tools" / "stub")
        self.configure(**{WORKER: self.cli(binary="~/custom tools/stub")})
        preflight = self.invoke(PREFLIGHT)
        self.assertEqual(preflight.returncode, 0, preflight.stderr)
        self.assertIn(str(tool), preflight.stdout)
        body, payload = self.result(self.invoke(RUNNER), 0)
        self.assertEqual(payload["binary"], str(tool))
        self.assertEqual(body, "custom tool\n")

    def test_plugin_root_placeholder_for_configured_tool(self):
        tool = self.stub("printf 'plugin path resolved\\n'\n")
        binary = "{pluginRoot}/" + os.path.relpath(tool, ROOT)
        self.configure(**{WORKER: self.cli(binary=binary, preflight={
            "command": [binary], "outputContains": "plugin path resolved",
        })})
        proc = self.invoke(PREFLIGHT)
        self.assertEqual(proc.returncode, 0, proc.stderr)
        body, payload = self.result(self.invoke(RUNNER), 0)
        self.assertEqual(body, "plugin path resolved\n")
        self.assertEqual(Path(payload["binary"]).resolve(), tool)

    def test_builtin_reviewer_uses_fake_codex_for_preflight_and_run(self):
        self.stub("if [[ $1 == login && $2 == status ]]; then printf 'Logged in (fake)\\n'; "
                  "elif [[ $1 == exec && \" $* \" == *' -s read-only '* ]]; then printf 'reviewed\\n'; "
                  "else exit 90; fi\n", self.bin / "codex")
        proc = self.invoke(PREFLIGHT, "reviewer-codex")
        self.assertEqual(proc.returncode, 0, proc.stderr)
        body, payload = self.result(self.invoke(RUNNER, "reviewer-codex"), 0)
        self.assertEqual(body, "reviewed\n")
        self.assertEqual(payload["binary"], str(self.bin / "codex"))

    def test_placeholder_expansion_does_not_reinterpret_replacements(self):
        text = "{binary}|{workdir}|{pluginRoot}|{dir}|{unknown}|{workdir}"
        values = dict(binary="/tool/{workdir}", workdir="/workspace/{pluginRoot}/{dir}")
        expected = f"/tool/{{workdir}}|/workspace/{{pluginRoot}}/{{dir}}|{ROOT}"
        suffix = "|{unknown}|/workspace/{pluginRoot}/{dir}"
        self.assertEqual(run_cli.substitute_placeholders(text, **values), expected + "|{dir}" + suffix)
        self.assertEqual(
            run_cli.substitute_placeholders(text, **values, extra_dir="/extra/{workdir}/{dir}"),
            expected + "|/extra/{workdir}/{dir}" + suffix,
        )

    def test_preflight_env_argv_and_failures(self):
        tool = self.stub("printf '%s|%s|%s\\n' \"$VALUE\" \"$PWD\" \"$1\" >&2\nexit \"$STATUS\"\n")
        literal = "; $(exit 91)"
        command = ["{binary}", literal]
        expected = f"preflight|{self.workdir}|{literal}"
        for status, output_contains, error in (
            ("0", expected, None), ("0", "missing substring", "did not contain"), ("9", expected, "exited 9"),
        ):
            with self.subTest(status=status, output_contains=output_contains):
                self.configure(**{WORKER: self.cli(env={"VALUE": "role"}, preflight={
                    "command": command, "env": {"VALUE": "preflight", "STATUS": status}, "outputContains": output_contains,
                })})
                proc = self.invoke(PREFLIGHT, env=dict(self.env, VALUE="outer"))
                if error is None:
                    self.assertEqual(proc.returncode, 0, proc.stderr)
                    self.assertIn(str(tool), proc.stdout)
                else:
                    self.assertEqual(proc.returncode, 1, proc.stderr)
                    self.assertIn(error, proc.stderr)
                    self.assertIn(expected, proc.stderr)

    def test_preflight_matches_output_discarded_from_bounded_diagnostics(self):
        self.stub("printf 'HEAD%080000dNEEDLE%080000dTAIL' 1 2 >&2\nexit \"$STATUS\"\n")
        for status, expected, error in (
            ("0", "NEEDLE", None), ("0", "not present", "did not contain"),
            ("9", "NEEDLE", "exited 9"),
        ):
            with self.subTest(status=status, expected=expected):
                self.configure(**{WORKER: self.cli(preflight={
                    "command": ["{binary}"], "env": {"STATUS": status}, "outputContains": expected,
                })})
                proc = self.invoke(PREFLIGHT)
                if error is None:
                    self.assertEqual(proc.returncode, 0, proc.stderr)
                    self.assertEqual(proc.stderr, "")
                else:
                    self.assertEqual(proc.returncode, 1, proc.stderr)
                    headline, _, body = proc.stderr.partition("\n")
                    self.assertIn(error, headline)
                    self.assertTrue(body.startswith("HEAD"))
                    self.assertTrue(body.endswith("TAIL\n"))
                    self.assertNotIn("NEEDLE", body)
                    self.assertIn("truncated", body)
                    self.assertLessEqual(len(body.encode("utf-8")), run_cli.DEFAULT_MAX_OUTPUT_BYTES + 1)

    def test_runner_args_stdin_and_git_detection(self):
        stub = self.bin / "fleet-test-stub"
        self.write(stub, "#!/usr/bin/env python3\n"
                         "import json, os, sys\n"
                         "print(json.dumps([sys.argv[1:], sys.stdin.read(), os.getcwd(), os.environ['VALUE']]))\n")
        stub.chmod(0o755)
        common = dict(args=["--root", "{pluginRoot}", "--cwd", "{workdir}"], nonGitArgs=["--no-git"], env={"VALUE": "role"})
        self.configure(**{
            WORKER: self.cli(**common, stdinArg="-", extraDirArgs=["--add-dir", "{dir}"]),
            "worker-arg": self.cli(**common, promptInput="arg", promptPrefixArgs=["-p"]),
        })
        prompt = "show $PWD; $(exit 91)\n"
        extra = self.base / "path with spaces"
        fixed_args = ["--root", str(ROOT), "--cwd", str(self.workdir)]
        body, payload = self.result(self.invoke(RUNNER, WORKER, "--add-dir", extra, stdin=prompt), 0)
        self.assertEqual(json.loads(body), [fixed_args + ["--no-git", "--add-dir", str(extra), "-"], prompt, str(self.workdir), "role"])
        self.assertEqual(payload["provider"], "openai")
        self.assertEqual(payload["workdir"], str(self.workdir))
        self.assertEqual(self.invoke(RUNNER, "worker-arg", "--add-dir", extra).returncode, 2)
        self.assertEqual(self.invoke(RUNNER, "worker-arg", stdin="  \n").returncode, 2)
        self.assertEqual(self.invoke(RUNNER, "worker-arg", "--timeout", 0).returncode, 2)
        foreign = self.base / "other repo"
        git_init = [str(self.bin / "git"), "init"]
        subprocess.run(git_init + [str(foreign)], env=self.env, check=True, capture_output=True)
        body, _ = self.result(self.invoke(
            RUNNER, WORKER, stdin=prompt,
            env=dict(self.env, GIT_DIR=str(foreign / ".git"), GIT_WORK_TREE=str(self.workdir)),
        ), 0)
        self.assertEqual(json.loads(body)[0], fixed_args + ["--no-git", "-"])
        subprocess.run(git_init + [str(self.workdir)], env=self.env, check=True, capture_output=True)
        body, _ = self.result(self.invoke(RUNNER, "worker-arg", stdin=prompt), 0)
        self.assertEqual(json.loads(body), [fixed_args + ["-p", prompt], "", str(self.workdir), "role"])

    def test_prompt_b64_preserves_unicode_and_shell_metacharacters_on_stdin_only(self):
        stub = self.bin / "fleet-test-stub"
        self.write(stub, "#!/usr/bin/env python3\nimport json, sys\n"
                         "print(json.dumps([sys.argv[1:], sys.stdin.buffer.read().decode('utf-8')]))\n")
        stub.chmod(0o755)
        self.configure(**{WORKER: self.cli(stdinArg="-")})
        prompt = "读 'quotes'; \"$HOME\" $(exit 91)\r\n\x00end\n"
        encoded = base64.b64encode(prompt.encode("utf-8")).decode("ascii")
        body, _ = self.result(self.invoke(RUNNER, WORKER, "--prompt-b64", stdin=encoded), 0)
        self.assertEqual(json.loads(body), [["-"], prompt])

    def test_prompt_b64_rejects_invalid_inputs_and_argv_roles_before_launch(self):
        self.stub("printf 'ran\\n' > invoked.txt\n")
        for encoded in ("$INVALID", "Zg", "Zg===", "Zh==", "Zg==\n", "Z g==", "/w==", "", "IAo="):
            with self.subTest(encoded=encoded):
                proc = self.invoke(RUNNER, WORKER, "--prompt-b64", stdin=encoded)
                self.assertEqual(proc.returncode, 2, (proc.stdout, proc.stderr))
                self.assertIn("prompt", proc.stderr)
                self.assertEqual(proc.stdout, "")
                self.assertFalse((self.workdir / "invoked.txt").exists())
        self.configure(**{WORKER: self.cli(promptInput="arg")})
        proc = self.invoke(RUNNER, WORKER, "--prompt-b64", stdin="Zg==")
        self.assertEqual(proc.returncode, 2, proc.stderr)
        self.assertIn("promptInput: stdin", proc.stderr)
        self.assertFalse((self.workdir / "invoked.txt").exists())
        self.assertEqual(self.invoke(PREFLIGHT, WORKER, "--prompt-b64").returncode, 2)

    def test_exit_codes_empty_review_and_no_alternate_cli(self):
        alternate = self.stub("printf 'unexpected retry\\n'\n", self.bin / "alternate")
        self.configure(**{WORKER: self.cli(), REVIEWER: self.cli(), "reviewer-other": self.cli(binary=str(alternate))})
        self.stub("printf '   \\n'; printf 'stderr is not an audit\\n' >&2\n")
        _, worker = self.result(self.invoke(RUNNER), 0)
        self.assertTrue(worker["emptyOutput"])
        _, review = self.result(self.invoke(RUNNER, REVIEWER), 5)
        self.assertTrue(review["emptyOutput"])
        self.assertEqual(review["exitCode"], 0)
        self.stub("printf 'changed\\n' > created.txt; printf 'partial\\n'; exit 9\n")
        body, failed = self.result(self.invoke(RUNNER, REVIEWER), 1)
        self.assertEqual(failed["exitCode"], 9)
        self.assertEqual(body, "partial\n")
        self.assertEqual((self.workdir / "created.txt").read_text(), "changed\n")

    def test_large_output_truncated_with_json_trailer(self):
        self.stub("printf 'HEAD'; printf '%02000d' 1; printf 'TAIL'\n")
        body, payload = self.result(self.invoke(RUNNER, WORKER, "--max-output-bytes", 300), 0)
        self.assertTrue(body.startswith("HEAD"))
        self.assertTrue(body.endswith("TAIL\n"))
        self.assertIn("truncated", body)
        self.assertLessEqual(len(body.encode("utf-8")), 301)
        self.assertFalse(payload["emptyOutput"])

    def test_long_stdin_and_both_output_streams_are_drained_with_independent_limits(self):
        stub = self.bin / "fleet-test-stub"
        self.write(stub, "#!/usr/bin/env python3\nimport sys\n"
                         "sys.stdout.buffer.write(b'OUT-HEAD-' + b'x' * 2000000)\n"
                         "sys.stderr.buffer.write(b'ERR-HEAD-' + b'y' * 2000000 + b'-ERR-TAIL')\n"
                         "sys.stderr.flush()\n"
                         "print(f'-OUT-TAIL-{len(sys.stdin.buffer.read())}')\n")
        stub.chmod(0o755)
        proc = self.invoke(RUNNER, WORKER, "--max-output-bytes", 200, "--timeout", 6, stdin="q" * 1000000)
        body, payload = self.result(proc, 0)
        self.assertEqual(payload["exitCode"], 0)
        self.assertTrue(body.startswith("OUT-HEAD-"))
        self.assertTrue(body.endswith("-OUT-TAIL-1000000\n"))
        self.assertIn("truncated", body)
        self.assertLessEqual(len(body.encode("utf-8")), 201)
        self.assertTrue(proc.stderr.startswith("ERR-HEAD-"))
        self.assertTrue(proc.stderr.endswith("-ERR-TAIL\n"))
        self.assertIn("truncated", proc.stderr)
        self.assertLessEqual(len(proc.stderr.encode("utf-8")), run_cli.DEFAULT_MAX_OUTPUT_BYTES + 1)

    def test_child_may_close_stdin_while_runner_is_writing(self):
        self.stub("exec 0<&-\nprintf 'not reading prompt\\n'\n")
        body, _ = self.result(self.invoke(RUNNER, stdin="p" * 1000000), 0)
        self.assertEqual(body, "not reading prompt\n")

    def test_capture_matches_after_incremental_utf8_decode_and_counts_rendered_bytes(self):
        capture = run_cli._OutputCapture(64, "A中B\ufffd")
        chunks = [b"HEAD" + b"x" * 100, b"A\xe4", b"\xb8", b"\xadB\xff", b"y" * 100 + b"TAIL"]
        for chunk in chunks:
            capture.feed(chunk)
        rendered = capture.render()
        self.assertTrue(capture.found)
        self.assertTrue(rendered.startswith("HEAD"))
        self.assertTrue(rendered.endswith("TAIL"))
        self.assertNotIn("A中B\ufffd", rendered)
        self.assertIn("truncated 152 bytes", rendered)
        self.assertEqual(len(rendered.encode("utf-8")), 64)
        self.assertLessEqual(len(capture.head), 64)
        self.assertLessEqual(sum(map(len, capture.tail)), 32)

    def test_project_cannot_configure_or_replace_cli_even_with_old_env(self):
        self.stub("printf 'should not run\\n'\n")
        for roles in ({"worker-new": self.cli()}, {WORKER: "google/gemini-helium-high"}, {WORKER: None}):
            self.write(self.project_config, json.dumps(roles))
            for wrapper in (PREFLIGHT, RUNNER):
                with self.subTest(roles=roles, wrapper=wrapper.name):
                    proc = self.invoke(wrapper, next(iter(roles)), env=dict(self.env, AGY_FLEET_ALLOW_PROJECT_CLI="1"))
                    self.assertEqual(proc.returncode, 1, proc.stderr)
                    self.assertEqual(proc.stdout, "")
                    self.assertIn(str(self.project_config), proc.stderr)

    def test_relative_path_entries_never_supply_executables(self):
        for directory in (self.base, self.workdir):
            for name in ("python3", "fleet-test-stub", "probe"):
                self.stub("printf 'relative PATH tool ran\\n'; exit 97\n", directory / "relbin" / name)
                self.stub("printf 'current-directory tool ran\\n'; exit 96\n", directory / name)
        env = dict(self.env, PATH=f":.:relbin:{self.bin}")
        for wrapper in (PREFLIGHT, RUNNER):
            blocked = self.invoke(wrapper, env=env)
            self.assertEqual(blocked.returncode, 127, (blocked.stdout, blocked.stderr))
            self.assertIn("no executable binary found", blocked.stderr)

        self.stub("printf 'trusted primary\\n'\n")
        for name in ("probe", "./probe", "relbin/probe"):
            self.configure(**{WORKER: self.cli(preflight={"command": [name], "env": {"PATH": f":.:relbin:{self.bin}"}})})
            blocked = self.invoke(PREFLIGHT, env=env)
            self.assertEqual(blocked.returncode, 1, blocked.stderr)
            self.assertIn("failed to start", blocked.stderr)
        self.stub("printf 'trusted preflight\\n'\n", self.bin / "probe")
        self.configure(**{WORKER: self.cli(preflight={"command": ["probe"], "outputContains": "trusted preflight", "env": {"PATH": f"relbin:{self.bin}"}})})
        ok = self.invoke(PREFLIGHT, env=env)
        self.assertEqual(ok.returncode, 0, ok.stderr)

        # Sanitize the CLI environment too, so tools called by the trusted CLI use absolute PATH entries.
        self.stub("probe\n")
        self.configure(**{WORKER: self.cli(env={"PATH": f":.:relbin:{self.bin}"})})
        body, _ = self.result(self.invoke(RUNNER, env=env), 0)
        self.assertEqual(body, "trusted preflight\n")

    def test_empty_cwd_is_rejected_before_cli_execution(self):
        self.stub("printf 'called\\n' > invoked.txt\n")
        self.configure(**{WORKER: self.cli(preflight={"command": ["{binary}"]})})
        for wrapper in (PREFLIGHT, RUNNER):
            with self.subTest(wrapper=wrapper.name):
                proc = self.invoke(wrapper, cwd_value="")
                self.assertEqual(proc.returncode, 2, (proc.stdout, proc.stderr))
                self.assertIn("--cwd must not be empty", proc.stderr)
                self.assertEqual(proc.stdout, "")
                self.assertFalse((self.base / "invoked.txt").exists())
                self.assertFalse((self.workdir / "invoked.txt").exists())

    def test_isolated_python_loads_local_resolver(self):
        self.stub("printf 'isolated ok\\n'\n")
        for subcommand in ("preflight", "run"):
            with self.subTest(subcommand=subcommand):
                proc = subprocess.run(
                    [sys.executable, "-I", "-B", str(ROOT / "scripts" / "lib" / "run_cli.py"),
                     subcommand, "--cwd", str(self.workdir), "--role", WORKER],
                    cwd=self.base, env=self.env, input="task\n", capture_output=True, text=True, timeout=12,
                )
                self.assertEqual(proc.returncode, 0, (proc.stdout, proc.stderr))
                self.assertIn("Preflight OK:" if subcommand == "preflight" else MARKER, proc.stdout)

    def test_wrapper_symlinks_and_missing_python(self):
        self.stub("printf 'ok\\n'\n")
        for wrapper in (PREFLIGHT, RUNNER):
            link = self.home / wrapper.name
            link.symlink_to(os.path.relpath(wrapper, self.home))
            proc = self.invoke(link, env=dict(self.env, PYTHONSAFEPATH="1"))
            self.assertEqual(proc.returncode, 0, proc.stderr)
            proc = self.invoke(wrapper, env=dict(self.env, PATH=str(self.workdir)))
            self.assertEqual(proc.returncode, 127, proc.stderr)
            self.assertIn("python3 is required", proc.stderr)

    def start_child_stub(self):
        self.stub("printf 'partial stdout\\n'; printf 'partial stderr\\n' >&2\n"
                  "sleep 30 &\nchild=$!\ntrap 'wait \"$child\"; exit 0' TERM\n"
                  "printf '%s\\n' \"$child\" > grandchild.pid\nwait \"$child\"\n")
        return self.workdir / "grandchild.pid"

    def assert_child_gone(self, pid_file):
        pid = int(pid_file.read_text())
        with self.assertRaises(ProcessLookupError):
            os.kill(pid, 0)

    def test_timeout_kills_entire_process_group(self):
        child = self.start_child_stub()
        self.configure(**{WORKER: self.cli(timeoutSeconds=30)})
        proc = self.invoke(RUNNER, WORKER, "--timeout", 1)
        body, payload = self.result(proc, 124)
        self.assertEqual(body, "partial stdout\n")
        self.assertIn("partial stderr\n", proc.stderr)
        self.assertTrue(payload["timedOut"])
        self.assertEqual(payload["exitCode"], 124)
        self.assert_child_gone(child)

    def test_preflight_timeout_is_nonzero_and_kills_process_group(self):
        child = self.start_child_stub()
        self.configure(**{WORKER: self.cli(preflight={"command": ["{binary}"], "timeoutSeconds": 1})})
        proc = self.invoke(PREFLIGHT)
        self.assertEqual(proc.returncode, 1, proc.stderr)
        self.assertIn("timed out", proc.stderr)
        self.assertIn("partial stdout\npartial stderr", proc.stderr)
        self.assert_child_gone(child)

    def test_preflight_sigterm_kills_entire_process_group(self):
        child = self.start_child_stub()
        self.configure(**{WORKER: self.cli(preflight={"command": ["{binary}"]})})
        with subprocess.Popen(
            [str(PREFLIGHT), "--cwd", str(self.workdir), "--role", WORKER],
            cwd=self.base, env=self.env, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True,
        ) as proc:
            try:
                deadline = time.monotonic() + 5
                while not child.exists() and proc.poll() is None and time.monotonic() < deadline:
                    time.sleep(0.02)
                self.assertTrue(child.exists(), "fake CLI did not start")
            finally:
                if proc.poll() is None:
                    proc.terminate()
                stdout, stderr = proc.communicate(timeout=10)
            self.assertEqual(proc.returncode, 143, (stdout, stderr))
        self.assert_child_gone(child)

    def test_readonly_reviewer_rejects_add_dir_and_write_sandbox_config(self):
        extra = self.base / "extra-dir"
        extra.mkdir()
        # Even when the configured binary is missing, run must reject readonly --add-dir with exit 2 (not 127).
        missing_proc = self.invoke(RUNNER, REVIEWER, "--add-dir", extra)
        self.assertEqual(missing_proc.returncode, 2, (missing_proc.stdout, missing_proc.stderr))
        self.assertIn("readonly", missing_proc.stderr)
        self.assertIn("--add-dir", missing_proc.stderr)

        self.stub("printf 'ran\\n' > invoked.txt\n")
        proc = self.invoke(RUNNER, REVIEWER, "--add-dir", extra)
        self.assertEqual(proc.returncode, 2, (proc.stdout, proc.stderr))
        self.assertIn("readonly", proc.stderr)
        self.assertIn("--add-dir", proc.stderr)
        self.assertFalse((self.workdir / "invoked.txt").exists())

        for cfg in (self.cli(extraDirArgs=["--add-dir", "{dir}"]), self.cli(args=["-s", "workspace-write"])):
            self.configure(**{REVIEWER: cfg})
            for wrapper in (PREFLIGHT, RUNNER):
                with self.subTest(cfg=cfg, wrapper=wrapper.name):
                    res = self.invoke(wrapper, REVIEWER)
                    self.assertEqual(res.returncode, 1, (res.stdout, res.stderr))
                    self.assertIn("readonly reviewer roles", res.stderr)
                    self.assertFalse((self.workdir / "invoked.txt").exists())

    def test_truncation_to_empty_output_returns_exit_5_for_readonly(self):
        self.stub("printf '\\xe4\\xb8\\xad'\n")
        for limit in (0, 1, 2):
            with self.subTest(limit=limit, role=REVIEWER):
                body, payload = self.result(self.invoke(RUNNER, REVIEWER, "--max-output-bytes", limit), 5)
                self.assertEqual(body, "")
                self.assertTrue(payload["emptyOutput"])
                self.assertEqual(payload["exitCode"], 0)
            with self.subTest(limit=limit, role=WORKER):
                body, payload = self.result(self.invoke(RUNNER, WORKER, "--max-output-bytes", limit), 0)
                self.assertEqual(body, "")
                self.assertTrue(payload["emptyOutput"])
        self.stub("printf '  \\xe4\\xb8\\xad'\n")
        body, payload = self.result(self.invoke(RUNNER, REVIEWER, "--max-output-bytes", 2), 5)
        self.assertEqual(body, "")
        self.assertTrue(payload["emptyOutput"])

        # Multi-byte output where only the truncation marker would remain (budget leaves no valid chars).
        self.stub("i=0; while [ \"$i\" -lt 100 ]; do printf '\\xe4\\xb8\\xad'; i=$((i + 1)); done\n")
        body, payload = self.result(self.invoke(RUNNER, REVIEWER, "--max-output-bytes", 32), 5)
        self.assertEqual(body, "")
        self.assertTrue(payload["emptyOutput"])
        self.assertEqual(payload["exitCode"], 0)

        # Oversized whitespace-only output must also drop the truncation marker and report emptyOutput=true.
        self.stub("printf '%65537s' ''\n")
        body, payload = self.result(self.invoke(RUNNER, REVIEWER), 5)
        self.assertEqual(body, "")
        self.assertTrue(payload["emptyOutput"])
        self.assertEqual(payload["exitCode"], 0)

    def test_invalid_role_id_exit_codes_match_across_entrypoints(self):
        self.stub("printf 'should not run\\n'\n")
        for role, expected_code, expected_text in (
            ("custom", 1, "invalid role ID"),
            ("reviewer-missing", 3, "missing or disabled"),
        ):
            res_proc = subprocess.run(
                [str(RESOLVER), "--cwd", str(self.workdir), "role", role],
                cwd=self.base, env=self.env, capture_output=True, text=True, timeout=12,
            )
            pre_proc = self.invoke(PREFLIGHT, role)
            run_proc = self.invoke(RUNNER, role)
            for name, proc in (("resolve", res_proc), ("preflight", pre_proc), ("run", run_proc)):
                with self.subTest(role=role, entry=name):
                    self.assertEqual(proc.returncode, expected_code, (proc.stdout, proc.stderr))
                    self.assertIn(expected_text, proc.stderr)

    def test_detect_git_worktree_handles_probe_failures(self):
        for error in ("cannot start git", "git exited 128", "git timed out"):
            with self.subTest(error=error), patch.object(
                run_cli.git_safe, "run_git", side_effect=run_cli.git_safe.GitError(error),
            ):
                self.assertFalse(run_cli.detect_git_worktree(self.workdir))
        for stdout, truncated, expected in (
            (b"true\n", True, False),
            (b"false\n", False, False),
            (b"true\n", False, True),
        ):
            with self.subTest(stdout=stdout, truncated=truncated), patch.object(
                run_cli.git_safe, "run_git", return_value=(stdout, truncated),
            ) as probe, patch.object(run_cli.time, "monotonic", return_value=100.0):
                self.assertEqual(run_cli.detect_git_worktree(self.workdir), expected)
                probe.assert_called_once_with(self.workdir, ["rev-parse", "--is-inside-work-tree"], deadline=102.0)


if __name__ == "__main__":
    unittest.main()
