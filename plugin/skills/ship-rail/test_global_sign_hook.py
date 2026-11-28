# build-kit — Copyright (c) 2026 House of Solance. PolyForm Noncommercial 1.0.0. Required Notice: Copyright (c) 2026 House of Solance (https://github.com/SolanceLab)
# solance-house — Copyright (c) 2026 House of Solance. PolyForm Noncommercial 1.0.0. Required Notice: Copyright (c) 2026 House of Solance (https://github.com/SolanceLab)
"""Tests for the global sign hook: real commits in temp repos under a temp GIT_CONFIG_GLOBAL.
Nothing here touches the real git config, a real repo or a real hook."""
import contextlib
import io
import os
import shutil
import stat
import subprocess
import sys
import tempfile
import unittest
from unittest import mock

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import global_sign_hook as gsh  # noqa: E402
import house_identity  # noqa: E402
import install_sign_hook  # noqa: E402
from test_install_sign_hook import FAKE_TOOL, read, write  # noqa: E402

HOUSE_HTTPS = "https://github.com/SolanceLab/demo.git"
HOUSE_SCP = "git@github.com:SolanceLab/demo.git"


def sh(repo, *a, check=True):
    return subprocess.run(["git", "-C", repo] + list(a), check=check, capture_output=True, text=True)


def cli(*argv):
    out, err = io.StringIO(), io.StringIO()
    with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
        code = gsh.main(list(argv))
    return code, out.getvalue(), err.getvalue()


class Base(unittest.TestCase):
    def setUp(self):
        self.root = tempfile.mkdtemp(prefix="globalhook-test-")
        self.addCleanup(shutil.rmtree, self.root, True)
        self.scan = os.path.join(self.root, "scan")
        os.makedirs(self.scan)
        self.hooks = os.path.join(self.root, "git-hooks")
        self.gconfig = os.path.join(self.root, "gitconfig")
        write(self.gconfig, "")
        tool = os.path.join(self.root, "tool", "fake-mark.py")
        write(tool, FAKE_TOOL)
        p = mock.patch.dict(os.environ, {"GIT_CONFIG_GLOBAL": self.gconfig, "GIT_CONFIG_NOSYSTEM": "1",
                                         "SHIP_RAIL_SOLANCE_MARK": tool,
                                         "HOME": self.root, "XDG_CONFIG_HOME": os.path.join(self.root, "xdg")})
        p.start()
        self.addCleanup(p.stop)
        os.environ.pop("SOLANCE_HOOKS_OFF", None)

    def repo(self, name, remote=None, notice=None):
        path = os.path.join(self.scan, name)
        subprocess.run(["git", "init", "-q", "-b", "main", path], check=True)
        sh(path, "config", "user.name", "T")
        sh(path, "config", "user.email", "t@example.com")
        if remote:
            sh(path, "remote", "add", "origin", remote)
        if notice:
            install_sign_hook.main([path, "--save-notice", notice])
        return path

    def commit(self, path, fname="a.py", text="x = 1\n", msg="change", extra_env=None):
        write(os.path.join(path, fname), text)
        sh(path, "add", "-A")
        env = dict(os.environ, **(extra_env or {}))
        return subprocess.run(["git", "-C", path, "commit", "-q", "-m", msg], capture_output=True,
                              text=True, env=env)

    def switch_on(self):
        code, out, err = cli("setup", "--apply", "--dir", self.hooks, "--root", self.scan)
        self.assertEqual(code, 0, out + err)

    def head_file(self, path, fname="a.py"):
        return sh(path, "show", "HEAD:" + fname).stdout


class TestEnforcement(Base):
    def test_https_and_scp_remotes_both_enforce(self):
        a = self.repo("a", HOUSE_HTTPS, "NOTICE")
        b = self.repo("b", HOUSE_SCP, "NOTICE")
        self.switch_on()
        for r in (a, b):
            self.assertEqual(self.commit(r).returncode, 0)
            self.assertIn("# NOTICE", self.head_file(r))

    def test_non_house_remote_passes_through_unsigned(self):
        r = self.repo("o", "https://github.com/someone/else.git", "NOTICE")
        self.switch_on()
        self.assertEqual(self.commit(r).returncode, 0)
        self.assertNotIn("# NOTICE", self.head_file(r))

    def test_no_remote_with_notice_enforces(self):
        r = self.repo("n", None, "NOTICE")
        self.switch_on()
        self.assertEqual(self.commit(r).returncode, 0)
        self.assertIn("# NOTICE", self.head_file(r))

    def test_no_remote_no_notice_passes_and_is_listed(self):
        r = self.repo("u")
        self.switch_on()
        self.assertEqual(self.commit(r).returncode, 0)
        self.assertNotIn("# NOTICE", self.head_file(r))
        _, out, _ = cli("report", "--dir", self.hooks, "--root", self.scan)
        self.assertIn("unresolved, no remote: " + r, out)

    def test_unreadable_remote_states(self):
        r = self.repo("e")
        with mock.patch.object(house_identity, "remote_urls", return_value=("error", [])):
            self.assertEqual(house_identity.identify(r)["state"], "unresolved-read-error")
            self.assertFalse(house_identity.identify(r)["enforce"])
            install_sign_hook.main([r, "--save-notice", "N"])
            self.assertTrue(house_identity.identify(r)["enforce"])

    def test_house_repo_without_notice_refused_then_save_notice_retry(self):
        r = self.repo("m", HOUSE_HTTPS)
        self.switch_on()
        bad = self.commit(r)
        self.assertNotEqual(bad.returncode, 0)
        self.assertIn("--save-notice", bad.stderr)
        self.assertIn("install_sign_hook.py", bad.stderr)  # the printed recovery names the installer, not lib/house_pre_commit.py
        self.assertNotIn("house_pre_commit.py", bad.stderr.split("--save-notice")[0].rsplit("run:", 1)[-1])
        # save-notice works even though a global hooks path is set
        self.assertEqual(install_sign_hook.main([r, "--save-notice", "NOTICE"]), 0)
        self.assertEqual(sh(r, "commit", "-q", "-m", "change", check=False).returncode, 0)
        self.assertIn("# NOTICE", self.head_file(r))

    def test_clean_automatic_merge_gets_the_house_check(self):
        r = self.repo("mg", HOUSE_HTTPS)  # no notice: the House check refuses
        self.commit(r, "base.py", "b = 1\n")  # before switch-on: no hooks yet
        sh(r, "checkout", "-q", "-b", "feat")
        self.commit(r, "f.py", "f = 1\n")
        sh(r, "checkout", "-q", "main")
        self.commit(r, "m.py", "m = 1\n")
        self.switch_on()
        res = sh(r, "merge", "--no-ff", "-m", "merge feat", "feat", check=False)
        self.assertNotEqual(res.returncode, 0)
        self.assertIn("--save-notice", res.stderr + res.stdout)

    def test_off_switch_skips_only_the_house_check(self):
        r = self.repo("s", HOUSE_HTTPS, "NOTICE")
        write(os.path.join(r, ".git", "hooks", "pre-commit"), "#!/bin/sh\necho ran > \"$PWD/.own-ran\"\n")
        os.chmod(os.path.join(r, ".git", "hooks", "pre-commit"), 0o755)
        self.switch_on()
        res = self.commit(r, extra_env={"SOLANCE_HOOKS_OFF": "1"})
        self.assertEqual(res.returncode, 0)
        self.assertNotIn("# NOTICE", self.head_file(r))
        self.assertTrue(os.path.exists(os.path.join(r, ".own-ran")))

    def test_off_switch_also_skips_the_old_per_repo_house_hook(self):
        r = self.repo("old", HOUSE_HTTPS, "NOTICE")
        hp = os.path.join(r, ".git", "hooks", "pre-commit")
        write(hp, "#!/bin/sh\n# ship-rail sign hook v1\necho ran > \"$PWD/.old-ran\"\nexit 1\n")
        os.chmod(hp, 0o755)
        self.switch_on()
        res = self.commit(r, extra_env={"SOLANCE_HOOKS_OFF": "1"})
        self.assertEqual(res.returncode, 0, res.stderr)
        self.assertFalse(os.path.exists(os.path.join(r, ".old-ran")))

    def test_commit_msg_house_check_refuses_forbidden_words(self):
        r = self.repo("w", HOUSE_HTTPS, "NOTICE")
        self.switch_on()
        res = self.commit(r, msg="add the watermark")
        self.assertNotEqual(res.returncode, 0)

    def test_linked_worktree_commit_is_checked(self):
        r = self.repo("wt", HOUSE_HTTPS, "NOTICE")
        self.switch_on()
        self.commit(r)
        wt = os.path.join(self.root, "wt-linked")
        sh(r, "worktree", "add", "-q", "-b", "side", wt)
        self.assertEqual(self.commit(wt, "b.py", "y = 2\n").returncode, 0)
        self.assertIn("# NOTICE", self.head_file(wt, "b.py"))


class TestChaining(Base):
    def hook(self, repo, name, body):
        p = os.path.join(repo, ".git", "hooks", name)
        write(p, "#!/bin/sh\n" + body)
        os.chmod(p, 0o755)

    def test_repo_hooks_run_first_and_house_check_sees_final_content(self):
        r = self.repo("c", HOUSE_HTTPS, "NOTICE")
        self.hook(r, "pre-commit", 'echo "# hooked" >> a.py\ngit add a.py\n')
        self.hook(r, "commit-msg", 'echo "hooked-msg" >> "$1"\n')
        self.switch_on()
        self.assertEqual(self.commit(r).returncode, 0)
        content = self.head_file(r)
        self.assertIn("# hooked", content)
        self.assertIn("# NOTICE", content)  # signed AFTER the repo hook changed the file
        self.assertIn("hooked-msg", sh(r, "log", "-1", "--format=%B").stdout)

    def test_failing_repo_hook_stops_the_commit(self):
        r = self.repo("f", HOUSE_HTTPS, "NOTICE")
        self.hook(r, "pre-commit", 'echo "repo hook says no" >&2\nexit 7\n')
        self.switch_on()
        res = self.commit(r)
        self.assertNotEqual(res.returncode, 0)
        self.assertIn("repo hook says no", res.stderr)

    def test_unrelated_hook_name_passes_through_with_arguments(self):
        bare = os.path.join(self.root, "bare.git")
        subprocess.run(["git", "init", "-q", "--bare", bare], check=True)
        r = self.repo("p", bare)
        self.hook(r, "pre-push", 'echo "$1" > "$PWD/.push-args"\ncat > "$PWD/.push-stdin"\n')
        self.switch_on()
        self.commit(r)
        self.assertEqual(sh(r, "push", "-q", "origin", "main", check=False).returncode, 0)
        self.assertEqual(read(os.path.join(r, ".push-args")).strip(), "origin")
        self.assertIn("refs/heads/main", read(os.path.join(r, ".push-stdin")))

    def test_old_marked_sign_hook_is_skipped(self):
        r = self.repo("old", HOUSE_HTTPS, "NOTICE")
        self.hook(r, "pre-commit", "# ship-rail sign hook v2\necho OLD-RAN >&2\nexit 1\n")
        self.switch_on()
        res = self.commit(r)
        self.assertEqual(res.returncode, 0, res.stderr)
        self.assertNotIn("OLD-RAN", res.stderr)

    def test_old_marked_hook_runs_when_global_check_will_not(self):
        # saved notice + non-House origin: the global check passes through, so the
        # repo's own (old marked) hook must still run as its own hook
        r = self.repo("keep", "https://example.com/other/demo.git", "NOTICE")
        self.hook(r, "pre-commit", "# ship-rail sign hook v2\necho OLD-RAN >&2\nexit 1\n")
        self.switch_on()
        res = self.commit(r)
        self.assertNotEqual(res.returncode, 0)
        self.assertIn("OLD-RAN", res.stderr)

    def test_old_unmarked_hook_is_reported_and_setup_stops(self):
        r = self.repo("bash", HOUSE_HTTPS, "NOTICE")
        self.hook(r, "pre-commit", "python3 ~/.claude/scripts/solance-mark.py verify .\n")
        code, out, err = cli("setup", "--apply", "--dir", self.hooks, "--root", self.scan)
        self.assertEqual(code, 2)
        self.assertIn("OLDER UNMARKED", out)
        self.assertIn("STOP", err)
        self.assertFalse(os.path.exists(self.hooks))
        self.assertEqual(gsh.global_hooks_path()[0], None)

    def test_dispatcher_never_calls_itself(self):
        r = self.repo("self", HOUSE_HTTPS, "NOTICE")
        os.makedirs(os.path.join(r, ".git"), exist_ok=True)
        self.switch_on()
        shutil.rmtree(os.path.join(r, ".git", "hooks"))
        os.symlink(self.hooks, os.path.join(r, ".git", "hooks"))
        self.assertEqual(self.commit(r).returncode, 0)


class TestPrePush(Base):
    def setUp(self):
        super().setUp()
        gh = os.path.join(self.root, "gh")
        write(gh, '#!/bin/sh\necho "${FAKE_VISIBILITY:-PUBLIC}"\n')
        os.chmod(gh, 0o755)
        self.pipeline = os.path.join(self.root, "PIPELINE.md")
        write(self.pipeline, "- nothing here\n")
        p = mock.patch.dict(os.environ, {"SIGN_GATE_GH": gh, "SIGN_GATE_ROOT_PIPELINE": self.pipeline})
        p.start()
        self.addCleanup(p.stop)
        for k in ("SIGN_GATE_OVERRIDE", "SIGN_GATE_REASON", "FAKE_VISIBILITY", "BUILD_KIT_SETTINGS",
                  "SHIP_RAIL_WORKSPACE"):
            os.environ.pop(k, None)

    def house(self, signed=True, fname="a.py"):
        r = self.repo("w", HOUSE_HTTPS, "NOTICE")  # origin stays the House URL, so enforce is True
        self.switch_on()
        res = self.commit(r, fname=fname, extra_env=None if signed else {"SOLANCE_HOOKS_OFF": "1"})
        self.assertEqual(res.returncode, 0, res.stderr)
        return r

    def public(self, r):
        bare = os.path.join(self.root, "public.git")  # a SECOND remote: origin keeps the House URL
        subprocess.run(["git", "init", "-q", "--bare", bare], check=True)
        sh(r, "remote", "add", "public", bare)
        self.assertTrue(house_identity.identify(r)["enforce"])
        return bare

    def push(self, r, *refspec, env=None):
        return subprocess.run(["git", "-C", r, "push", "-q", "public"] + list(refspec), capture_output=True,
                              text=True, env=dict(os.environ, **(env or {})))

    def on_remote(self, bare, ref):
        return subprocess.run(["git", "--git-dir", bare, "rev-parse", "--verify", "-q", ref],
                              capture_output=True).returncode == 0

    def direct(self, r, url, line, env=None):
        return subprocess.run([os.path.join(self.hooks, "pre-push"), "origin", url], input=line, cwd=r,
                              capture_output=True, text=True, env=dict(os.environ, **(env or {})))

    def test_unsigned_push_to_public_is_refused(self):
        r = self.house(signed=False)
        b = self.public(r)
        res = self.push(r, "main")
        self.assertNotEqual(res.returncode, 0)
        self.assertIn("not fully signed", res.stderr)
        self.assertFalse(self.on_remote(b, "refs/heads/main"))

    def test_signed_push_passes(self):
        r = self.house()
        b = self.public(r)
        res = self.push(r, "main")
        self.assertEqual(res.returncode, 0, res.stderr)
        self.assertTrue(self.on_remote(b, "refs/heads/main"))

    def test_private_github_repo_passes_unsigned(self):
        r = self.house(signed=False)
        sha = sh(r, "rev-parse", "HEAD").stdout.strip()
        line = "refs/heads/main %s refs/heads/main %s\n" % (sha, "0" * 40)
        self.assertEqual(self.direct(r, HOUSE_HTTPS, line, {"FAKE_VISIBILITY": "PRIVATE"}).returncode, 0)
        res = self.direct(r, HOUSE_HTTPS, line, {"FAKE_VISIBILITY": "PUBLIC"})
        self.assertNotEqual(res.returncode, 0)
        self.assertIn("not fully signed", res.stderr)
        write(self.pipeline, "- **demo** · id: demo · access: going-public\n")
        self.assertNotEqual(self.direct(r, HOUSE_HTTPS, line, {"FAKE_VISIBILITY": "PRIVATE"}).returncode, 0)

    def test_private_origin_does_not_cover_another_remote(self):
        r = self.house(signed=False)
        self.public(r)
        self.assertNotEqual(self.push(r, "main", env={"FAKE_VISIBILITY": "PRIVATE"}).returncode, 0)

    def test_remote_ref_delete_passes(self):
        r = self.house(signed=False)
        b = self.public(r)
        self.assertEqual(self.push(r, "main:refs/heads/old", env={"SOLANCE_HOOKS_OFF": "1"}).returncode, 0)
        self.assertEqual(self.push(r, "--delete", "old").returncode, 0)
        self.assertFalse(self.on_remote(b, "refs/heads/old"))
        line = "(delete) %s refs/heads/x %s\n" % ("0" * 64, "a" * 64)
        self.assertEqual(self.direct(r, HOUSE_HTTPS, line).returncode, 0)

    def test_override_needs_a_reason(self):
        r = self.house(signed=False)
        self.public(r)
        res = self.push(r, "main", env={"SIGN_GATE_OVERRIDE": "1"})
        self.assertNotEqual(res.returncode, 0)
        self.assertIn("SIGN_GATE_REASON", res.stderr)
        res = self.push(r, "main", env={"SIGN_GATE_OVERRIDE": "1", "SIGN_GATE_REASON": "restore"})
        self.assertEqual(res.returncode, 0, res.stderr)
        self.assertIn("restore", res.stderr)

    def test_no_signer_skips(self):
        r = self.house(signed=False)
        self.public(r)
        env = dict(os.environ)
        del env["SHIP_RAIL_SOLANCE_MARK"]  # HOME is the temp root: no settings file, no default script
        res = subprocess.run(["git", "-C", r, "push", "-q", "public", "main"], env=env, capture_output=True,
                             text=True)
        self.assertEqual(res.returncode, 0, res.stderr)
        self.assertIn("SKIP, no signer set in ~/.config/build-kit/settings.json", res.stderr)

    def test_missing_configured_signer_refused(self):
        r = self.house()
        self.public(r)
        res = self.push(r, "main", env={"SHIP_RAIL_SOLANCE_MARK": os.path.join(self.root, "nope.py")})
        self.assertNotEqual(res.returncode, 0)
        self.assertIn("signer is missing", res.stderr)
        write(os.path.join(self.root, ".config", "build-kit", "settings.json"), "{bad")
        env = dict(os.environ)
        del env["SHIP_RAIL_SOLANCE_MARK"]
        res = subprocess.run(["git", "-C", r, "push", "-q", "public", "main"], env=env, capture_output=True,
                             text=True)
        self.assertNotEqual(res.returncode, 0)
        self.assertIn("could not read the signer setting", res.stderr)

    def test_non_house_repo_is_untouched(self):
        r = self.repo("o", "https://github.com/someone/else.git")
        self.switch_on()
        self.assertEqual(self.commit(r).returncode, 0)
        bare = os.path.join(self.root, "public.git")
        subprocess.run(["git", "init", "-q", "--bare", bare], check=True)
        sh(r, "remote", "add", "public", bare)
        res = self.push(r, "main")
        self.assertEqual(res.returncode, 0, res.stderr)
        self.assertNotIn("pre-push:", res.stderr)

    def test_code_free_push_is_refused(self):
        r = self.house(fname="README.md")
        self.public(r)
        res = self.push(r, "main")
        self.assertNotEqual(res.returncode, 0)
        self.assertIn("no Python, JavaScript or TypeScript", res.stderr)

    def test_verify_needs_signature_intact(self):
        r = self.house()
        self.public(r)
        tool = os.path.join(self.root, "quiet-mark.py")
        write(tool, "print('ok')\n")
        res = self.push(r, "main", env={"SHIP_RAIL_SOLANCE_MARK": tool})
        self.assertNotEqual(res.returncode, 0)

    def test_push_by_house_url_is_enforced_when_origin_is_not_house(self):
        r = self.repo("o", "https://github.com/someone/else.git")
        self.switch_on()
        self.assertEqual(self.commit(r).returncode, 0)
        sha = sh(r, "rev-parse", "HEAD").stdout.strip()
        line = "refs/heads/main %s refs/heads/main %s\n" % (sha, "0" * 40)
        res = self.direct(r, HOUSE_HTTPS, line)
        self.assertNotEqual(res.returncode, 0)
        self.assertIn("not fully signed", res.stderr)

    def test_non_ascii_file_names_count_as_code(self):
        r = self.house(fname="\u00e9.py")
        self.public(r)
        res = self.push(r, "main")
        self.assertEqual(res.returncode, 0, res.stderr)

    def test_relative_signer_path_still_resolves(self):
        r = self.house()
        self.public(r)
        tool = os.path.join(self.root, "gate-tool.py")
        write(tool, FAKE_TOOL)
        res = self.push(r, "main", env={"SHIP_RAIL_SOLANCE_MARK": os.path.relpath(tool, r)})
        self.assertEqual(res.returncode, 0, res.stderr)

    def test_repo_own_pre_push_gets_stdin_before_the_house_check(self):
        r = self.house()
        hook = os.path.join(r, ".git", "hooks", "pre-push")
        write(hook, '#!/bin/sh\ncat > "$PWD/.push-stdin"\n')
        os.chmod(hook, 0o755)
        self.public(r)
        res = self.push(r, "main")
        self.assertEqual(res.returncode, 0, res.stderr)
        self.assertIn("refs/heads/main", read(os.path.join(r, ".push-stdin")))


class TestSetupRollback(Base):
    def test_setup_without_apply_writes_nothing(self):
        self.repo("a", HOUSE_HTTPS, "NOTICE")
        code, out, _ = cli("setup", "--dir", self.hooks, "--root", self.scan)
        self.assertEqual(code, 0)
        self.assertIn("Nothing written", out)
        self.assertFalse(os.path.exists(self.hooks))
        self.assertIsNone(gsh.global_hooks_path()[0])

    def test_setup_then_rollback_restores_the_config(self):
        before = read(self.gconfig)
        self.repo("a", HOUSE_HTTPS, "NOTICE")
        self.switch_on()
        self.assertEqual(cli("check", "--dir", self.hooks)[0], 0)
        self.assertEqual(cli("rollback", "--dir", self.hooks)[0], 0)
        self.assertIsNone(gsh.global_hooks_path()[0])
        self.assertEqual(read(self.gconfig).strip(), before.strip() if "hooksPath" not in read(self.gconfig) else "")
        self.assertEqual(cli("check", "--dir", self.hooks)[0], 1)

    def test_rollback_fails_when_an_included_entry_keeps_the_path(self):
        inc = os.path.join(self.root, "inc.gitconfig")
        subprocess.run(["git", "config", "-f", inc, "core.hooksPath", self.hooks], check=True)
        subprocess.run(["git", "config", "--global", "include.path", inc], check=True)
        subprocess.run(["git", "config", "--global", "core.hooksPath", self.hooks], check=True)
        code, _, err = cli("rollback", "--dir", self.hooks)
        self.assertEqual(code, 2)
        self.assertIn("still", err)
        self.assertIn("inc.gitconfig", err)

    def test_setup_stops_when_another_global_path_is_set(self):
        subprocess.run(["git", "config", "--global", "core.hooksPath", "/somewhere/else"], check=True)
        code, _, err = cli("setup", "--apply", "--dir", self.hooks, "--root", self.scan)
        self.assertEqual(code, 2)
        self.assertIn("already set", err)
        self.assertEqual(gsh.global_hooks_path()[0], "/somewhere/else")

    def test_setup_stops_when_hookspath_comes_from_an_included_file(self):
        inc = os.path.join(self.root, "included.conf")
        write(inc, "[core]\n\thooksPath = /included/hooks\n")
        write(self.gconfig, "[include]\n\tpath = %s\n" % inc)
        self.repo("a", HOUSE_HTTPS, "NOTICE")
        code, _, err = cli("setup", "--apply", "--dir", self.hooks, "--root", self.scan)
        self.assertEqual(code, 2)
        self.assertIn("/included/hooks", err)
        self.assertIn(inc, err)
        self.assertFalse(os.path.exists(self.hooks))

    def test_setup_stops_on_a_conditional_include_without_hookspath_today(self):
        # an includeIf applies per checkout; one read cannot see what it sets elsewhere, so any include stops setup
        inc = os.path.join(self.root, "work.conf")
        write(inc, "[user]\n\tname = x\n")
        write(self.gconfig, "[includeIf \"gitdir:%s/\"]\n\tpath = %s\n" % (self.scan, inc))
        self.repo("a", HOUSE_HTTPS, "NOTICE")
        code, _, err = cli("setup", "--apply", "--dir", self.hooks, "--root", self.scan)
        self.assertEqual(code, 2)
        self.assertIn("includes other files", err)
        self.assertFalse(os.path.exists(self.hooks))

    def test_off_switch_is_one_action_and_repeatable(self):
        self.repo("a", HOUSE_HTTPS, "NOTICE")
        self.switch_on()
        self.switch_on()
        for _ in range(2):
            self.assertEqual(cli("rollback", "--dir", self.hooks)[0], 0)
        shutil.rmtree(self.hooks)  # absent folder + unset path is still a clean exit 0
        code, out, _ = cli("rollback", "--dir", self.hooks)
        self.assertEqual(code, 0)
        self.assertIn("nothing to roll back", out)
        self.assertIsNone(gsh.global_hooks_path()[0])
        self.assertEqual(cli("check", "--dir", self.hooks)[0], 1)

    def test_rollback_when_unset_says_nothing_to_roll_back(self):
        code, out, _ = cli("rollback", "--dir", self.hooks)
        self.assertEqual(code, 0)
        self.assertIn("nothing to roll back", out)

    def test_rollback_leaves_the_folder_in_place(self):
        self.repo("a", HOUSE_HTTPS, "NOTICE")
        self.switch_on()
        cli("rollback", "--dir", self.hooks)
        self.assertEqual(gsh.folder_problems(self.hooks), [])

    def test_rollback_path_only_from_an_include_names_that_file(self):
        inc = os.path.join(self.root, "only-inc.gitconfig")
        subprocess.run(["git", "config", "-f", inc, "core.hooksPath", self.hooks], check=True)
        subprocess.run(["git", "config", "--global", "include.path", inc], check=True)
        code, _, err = cli("rollback", "--dir", self.hooks)
        self.assertEqual(code, 2)
        self.assertIn("only-inc.gitconfig", err)

    def test_rollback_leaves_a_foreign_global_path_alone(self):
        subprocess.run(["git", "config", "--global", "core.hooksPath", "/somewhere/else"], check=True)
        self.assertEqual(cli("rollback", "--dir", self.hooks)[0], 2)
        self.assertEqual(gsh.global_hooks_path()[0], "/somewhere/else")

    def test_check_flags_a_modified_dispatcher(self):
        self.repo("a", HOUSE_HTTPS, "NOTICE")
        self.switch_on()
        with open(os.path.join(self.hooks, "pre-commit"), "a") as f:
            f.write("# tampered\n")
        self.assertEqual(cli("check", "--dir", self.hooks)[0], 1)

    def test_every_documented_hook_name_is_installed_executable(self):
        self.repo("a", HOUSE_HTTPS, "NOTICE")
        self.switch_on()
        for n in gsh.HOOK_NAMES:
            self.assertTrue(os.access(os.path.join(self.hooks, n), os.X_OK), n)


class TestReviewFixes(Base):
    def test_setup_refuses_to_overwrite_a_foreign_hook(self):
        self.repo("a", HOUSE_HTTPS, "NOTICE")
        os.makedirs(self.hooks)
        mine = os.path.join(self.hooks, "pre-push")
        with open(mine, "w") as f:
            f.write("#!/bin/sh\necho mine\n")
        code, _, err = cli("setup", "--apply", "--root", self.scan, "--dir", self.hooks)
        self.assertEqual(code, 2)
        self.assertIn("will not overwrite", err)
        self.assertEqual(read(mine), "#!/bin/sh\necho mine\n")
        self.assertIsNone(gsh.global_hooks_path()[0])

    def test_upgrade_replaces_an_older_copy_of_ours_and_nothing_else(self):
        self.repo("a", HOUSE_HTTPS, "NOTICE")
        self.switch_on()
        old = os.path.join(self.hooks, "lib", "house_pre_commit.py")
        write(old, "#!/usr/bin/env python3\n# ship-rail sign hook v1\nprint('old')\n")
        code, _, err = cli("setup", "--apply", "--root", self.scan, "--dir", self.hooks)
        self.assertEqual(code, 2)  # without --upgrade the older copy is refused
        code, out, err = cli("setup", "--apply", "--upgrade", "--root", self.scan, "--dir", self.hooks)
        self.assertEqual(code, 0, out + err)
        self.assertIn("will upgrade", out)
        self.assertEqual(cli("check", "--dir", self.hooks)[0], 0)
        foreign = os.path.join(self.hooks, "pre-push")
        write(foreign, "#!/bin/sh\necho mine\n")
        code, _, err = cli("setup", "--apply", "--upgrade", "--root", self.scan, "--dir", self.hooks)
        self.assertEqual(code, 2)
        self.assertIn("not a recognised older copy", err)
        self.assertEqual(read(foreign), "#!/bin/sh\necho mine\n")

    def test_upgrade_never_replaces_a_newer_copy(self):
        self.repo("a", HOUSE_HTTPS, "NOTICE")
        self.switch_on()
        newer = os.path.join(self.hooks, "lib", "house_pre_commit.py")
        write(newer, "#!/usr/bin/env python3\n# ship-rail sign hook v99\n")
        code, _, err = cli("setup", "--apply", "--upgrade", "--root", self.scan, "--dir", self.hooks)
        self.assertEqual(code, 2)

    def test_credentials_in_an_unknown_remote_url_are_never_printed(self):
        self.repo("odd", "ssh://user:s3cret@github.com/SolanceLab/demo.git")
        code, out, err = cli("report", "--root", self.scan, "--dir", self.hooks)
        self.assertNotIn("s3cret", out + err)
        code, out, err = cli("report", "--json", "--root", self.scan, "--dir", self.hooks)
        self.assertNotIn("s3cret", out + err)

    def test_proc_receive_is_not_installed(self):
        self.assertNotIn("proc-receive", gsh.HOOK_NAMES)

    def test_repo_hook_without_shebang_runs_through_sh(self):
        r = self.repo("a", "https://example.com/x.git")
        hook = os.path.join(r, ".git", "hooks", "pre-commit")
        with open(hook, "w") as f:
            f.write("echo ran > ran.txt\n")
        os.chmod(hook, 0o755)
        self.switch_on()
        self.commit(r)
        self.assertTrue(os.path.exists(os.path.join(r, "ran.txt")))


class TestReport(Base):
    def test_fixtures(self):
        local = self.repo("local", HOUSE_HTTPS, "NOTICE")
        sh(local, "config", "core.hooksPath", os.path.join(local, ".git", "hooks"))
        wtmain = self.repo("wtmain", HOUSE_HTTPS, "NOTICE")
        self.commit(wtmain)
        wt = os.path.join(self.root, "outside-worktree")  # outside the scan root
        sh(wtmain, "worktree", "add", "-q", "-b", "side", wt)
        self.repo("noremote")
        mixed = self.repo("mixed", HOUSE_HTTPS)
        sh(mixed, "remote", "set-url", "--push", "origin", "https://example.com/x.git")
        odd = self.repo("odd", "ssh://git@github.com/SolanceLab/demo.git")
        locked = os.path.join(self.scan, "locked")
        os.makedirs(locked)
        os.chmod(locked, 0)
        self.addCleanup(os.chmod, locked, stat.S_IRWXU)
        os.makedirs(os.path.join(self.scan, "pkg", "node_modules", "dep", ".git"))
        code, out, _ = cli("report", "--dir", self.hooks, "--root", self.scan)
        self.assertEqual(code, 0)
        self.assertIn("local core.hooksPath override", out)
        self.assertIn(os.path.join(local, ".git", "hooks"), out)
        self.assertIn(os.path.realpath(wt), out.replace(wt, os.path.realpath(wt)))  # worktree listed
        self.assertIn("unresolved, no remote", out)
        self.assertIn("mixed URLs: " + mixed, out)
        self.assertIn("ssh://git@github.com/SolanceLab/demo.git", out)  # unknown URL form listed
        self.assertIn("unreadable: " + locked, out)
        self.assertIn("excluded: 1 node_modules", out)
        self.assertNotIn("dep", out.split("excluded")[0])  # nothing found inside node_modules
        self.assertIn(odd, out)

    def test_empty_hookspath_override_reported(self):
        r = self.repo("emptyo", HOUSE_HTTPS, "NOTICE")
        sh(r, "config", "core.hooksPath", "")
        code, out, _ = cli("report", "--dir", self.hooks, "--root", self.scan)
        self.assertIn("local core.hooksPath override", out)
        self.assertIn("overrides (git never reaches the global folder): " + r, out)

    def test_proc_receive_stops_setup(self):
        r = self.repo("procr", "https://example.com/x.git")
        hook = os.path.join(r, ".git", "hooks", "proc-receive")
        with open(hook, "w") as f:
            f.write("#!/bin/sh\nexit 0\n")
        os.chmod(hook, 0o755)
        code, _, err = cli("setup", "--dir", self.hooks, "--root", self.scan)
        self.assertEqual(code, 2)
        self.assertIn("proc-receive", err)

    def test_report_marks_covered_after_setup(self):
        r = self.repo("a", HOUSE_HTTPS, "NOTICE")
        self.switch_on()
        rep = gsh.build_report([self.scan], self.hooks)
        row = [x for x in rep["checkouts"] if x["path"] == r][0]
        self.assertEqual(row["coverage"], "covered")


class TestIdentityUnits(unittest.TestCase):
    def test_match_url_forms(self):
        for u in ("https://github.com/SolanceLab/x", "https://github.com/SolanceLab/x.git",
                  "git@github.com:SolanceLab/x.git"):
            self.assertEqual(house_identity.match_url(u), "x")
        for u in ("https://github.com/Other/x.git", "ssh://git@github.com/SolanceLab/x",
                  "https://github.com/SolanceLab/../x", "https://evil.com/SolanceLab/x"):
            self.assertIsNone(house_identity.match_url(u))




class TestRefusedCommitPreflight(Base):
    """setup tries the hooks on a throwaway clone of each House checkout before switching on."""

    def messy_house(self):
        r = self.repo("messy", HOUSE_HTTPS, "NOTICE")
        write(os.path.join(r, "old.py"), "w = 0\n")
        write(os.path.join(r, "lib", "older.py"), "v = 0\n")
        sh(r, "add", "-A")
        sh(r, "commit", "-q", "-m", "old")
        write(os.path.join(r, "loose.py"), "loose = 1\n")   # untracked in the real checkout
        return r

    def snap(self, r):
        return gsh.tree_hashes(r), sh(r, "status", "--porcelain").stdout

    def test_clean_hooks_pass_the_preflight_and_the_real_checkout_is_untouched(self):
        r = self.messy_house()
        before = self.snap(r)
        code, out, err = cli("setup", "--dir", self.hooks, "--root", self.scan)
        self.assertEqual(code, 0, out + err)
        self.assertEqual(before, self.snap(r))

    def test_hooks_that_stamp_unstaged_files_stop_setup(self):
        r = self.messy_house()
        stamping = ("#!/bin/sh\n# ship-rail sign hook v2\nfor f in $(git ls-files '*.py'); do "
                    "printf '# NOTICE\\n' | cat - \"$f\" > \"$f.new\" && mv \"$f.new\" \"$f\"; done\nexit 0\n")
        real = install_sign_hook.expected_hooks()
        with mock.patch.object(install_sign_hook, "expected_hooks",
                               return_value={"pre-commit": stamping, "commit-msg": real["commit-msg"]}):
            code, out, err = cli("setup", "--apply", "--dir", self.hooks, "--root", self.scan)
        self.assertEqual(code, 2, out + err)
        self.assertIn("changed", err)
        self.assertIn("nobody staged", err)
        self.assertFalse(os.path.exists(self.hooks))
        self.assertIsNone(gsh.global_hooks_path()[0])
        self.assertEqual(read(os.path.join(r, "old.py")), "w = 0\n")

    def test_hooks_that_refuse_every_commit_stop_setup(self):
        self.messy_house()
        real = install_sign_hook.expected_hooks()
        refusing = "#!/bin/sh\n# ship-rail sign hook v2\necho verify-failed >&2\nexit 1\n"
        with mock.patch.object(install_sign_hook, "expected_hooks",
                               return_value={"pre-commit": refusing, "commit-msg": real["commit-msg"]}):
            code, out, err = cli("setup", "--apply", "--dir", self.hooks, "--root", self.scan)
        self.assertEqual(code, 2, out + err)
        self.assertIn("would be refused", err)
        self.assertFalse(os.path.exists(self.hooks))


class TestProbeIgnoresGlobalSigning(Base):
    def test_preflight_passes_when_global_config_demands_a_signer_that_is_missing(self):
        write(self.gconfig, "[commit]\n\tgpgSign = true\n[tag]\n\tgpgSign = true\n"
                            "[gpg]\n\tprogram = /nonexistent/signer\n")
        self.repo("a", HOUSE_HTTPS, "NOTICE")
        code, out, err = cli("setup", "--dir", self.hooks, "--root", self.scan)
        self.assertEqual(code, 0, out + err)


class TestCommitByPath(Base):
    """git commit -- <paths> runs the hook on a temporary index; the main index must end up signed too."""

    def setUp(self):
        super().setUp()
        self.r = self.repo("p", HOUSE_HTTPS, "NOTICE")
        self.switch_on()
        for f in ("a.py", "b.py", "f.py"):
            write(os.path.join(self.r, f), "v = 0\n")
        sh(self.r, "add", "-A")
        sh(self.r, "commit", "-q", "-m", "base")

    def status(self):
        return sh(self.r, "status", "--porcelain").stdout

    def test_plain_commit_is_clean_and_signed(self):
        write(os.path.join(self.r, "f.py"), "v = 1\n")
        sh(self.r, "add", "f.py")
        sh(self.r, "commit", "-q", "-m", "x")
        self.assertEqual(self.status(), "")
        self.assertIn("# NOTICE", self.head_file(self.r, "f.py"))

    def test_commit_by_path_without_add_leaves_clean_status(self):
        write(os.path.join(self.r, "f.py"), "v = 1\n")
        res = sh(self.r, "commit", "-q", "-m", "x", "--", "f.py", check=False)
        self.assertEqual(res.returncode, 0, res.stderr)
        self.assertNotIn("warning", res.stderr)
        self.assertEqual(self.status(), "")
        self.assertIn("# NOTICE", self.head_file(self.r, "f.py"))
        self.assertEqual(read(os.path.join(self.r, "f.py")), self.head_file(self.r, "f.py"))

    def test_commit_by_path_keeps_other_staged_changes(self):
        write(os.path.join(self.r, "a.py"), "v = 1\n")
        write(os.path.join(self.r, "b.py"), "v = 2\n")
        sh(self.r, "add", "a.py", "b.py")
        res = sh(self.r, "commit", "-q", "-m", "x", "--", "a.py", check=False)
        self.assertEqual(res.returncode, 0, res.stderr)
        self.assertNotIn("warning", res.stderr)
        self.assertIn("# NOTICE", self.head_file(self.r, "a.py"))
        self.assertEqual(self.status(), "M  b.py\n")
        self.assertIn("v = 2", sh(self.r, "show", ":b.py").stdout)

    def test_commit_all_is_clean(self):
        write(os.path.join(self.r, "f.py"), "v = 1\n")
        res = sh(self.r, "commit", "-q", "-a", "-m", "x", check=False)
        self.assertEqual(res.returncode, 0, res.stderr)
        self.assertNotIn("warning", res.stderr)
        self.assertEqual(self.status(), "")
        self.assertIn("# NOTICE", self.head_file(self.r, "f.py"))


class TestUpdate(Base):
    def snap(self):
        out = {}
        for cur, _, files in os.walk(self.hooks):
            for f in files:
                p = os.path.join(cur, f)
                out[p] = (open(p, "rb").read(), os.stat(p).st_mtime_ns)
        return out

    def leftovers(self):
        return [n for n in os.listdir(self.root) if ".old-" in n or ".new-" in n]

    def test_current_is_noop_then_old_copy_refreshed(self):
        self.switch_on()
        before = self.snap()
        code, out, err = cli("update", "--dir", self.hooks)
        self.assertEqual((code, out.strip()), (0, "already current"), err)
        self.assertEqual(before, self.snap())
        victim = os.path.join(self.hooks, "lib", "house_pre_commit.py")
        text = read(victim)
        write(victim, text + "# old version\n")
        code, out, err = cli("update", "--dir", self.hooks)
        self.assertEqual((code, out.strip()), (0, "updated: 1 files changed"), err)
        self.assertEqual(read(victim), text)
        self.assertEqual(cli("check", "--dir", self.hooks)[0], 0)
        self.assertEqual(cli("update", "--dir", self.hooks)[1].strip(), "already current")
        self.assertEqual(self.leftovers(), [])

    def test_update_after_real_commit_keeps_pyc_allowed(self):
        self.switch_on()
        r = self.repo("pycrepo", HOUSE_HTTPS, "NOTICE")
        self.commit(r)
        pyc = os.path.join(self.hooks, "lib", "__pycache__")
        if not os.path.isdir(pyc):
            os.makedirs(pyc)
            write(os.path.join(pyc, "house_identity.cpython-39.pyc"), "x")
        victim = os.path.join(self.hooks, "lib", "house_pre_commit.py")
        write(victim, read(victim) + "# old\n")
        code, out, err = cli("update", "--dir", self.hooks)
        self.assertEqual(code, 0, err)
        self.assertEqual(cli("check", "--dir", self.hooks)[0], 0)

    def test_unexpected_or_empty_dir_and_other_pyc_refused(self):
        self.switch_on()
        for rel in ("junk", os.path.join("lib", "__pycache__", "sub")):
            d = os.path.join(self.hooks, rel)
            os.makedirs(d)
            code, out, err = cli("update", "--dir", self.hooks)
            self.assertEqual(code, 2)
            self.assertIn(rel, err)
            os.rmdir(d)
        write(os.path.join(self.hooks, "lib", "__pycache__", "evil.pyc"), "x")
        self.assertEqual(cli("update", "--dir", self.hooks)[0], 2)

    def test_stale_staging_names_do_not_collide(self):
        self.switch_on()
        victim = os.path.join(self.hooks, "lib", "house_pre_commit.py")
        write(victim, read(victim) + "# old\n")
        stale = "%s.new-%d" % (self.hooks, os.getpid())
        os.makedirs(stale)
        write(os.path.join(stale, "junk"), "stale")
        code, out, err = cli("update", "--dir", self.hooks)
        self.assertEqual(code, 0, err)
        self.assertFalse(os.path.exists(os.path.join(self.hooks, "junk")))

    def test_foreign_file_refused(self):
        self.switch_on()
        victim = os.path.join(self.hooks, "lib", "house_pre_commit.py")
        write(victim, read(victim) + "# old\n")
        write(os.path.join(self.hooks, "mine.sh"), "#!/bin/sh\necho hi\n")
        before = self.snap()
        code, out, err = cli("update", "--dir", self.hooks)
        self.assertEqual(code, 2)
        self.assertIn("mine.sh", err)
        self.assertEqual(before, self.snap())

    def test_unmarked_expected_name_refused(self):
        self.switch_on()
        write(os.path.join(self.hooks, "pre-commit"), "#!/bin/sh\nexit 0\n")
        before = self.snap()
        code, _, err = cli("update", "--dir", self.hooks)
        self.assertEqual(code, 2)
        self.assertIn("pre-commit", err)
        self.assertEqual(before, self.snap())

    def test_hookspath_unset_or_elsewhere_refused(self):
        self.switch_on()
        write(os.path.join(self.hooks, "lib", "house_pre_commit.py"), "# old\n")
        before = self.snap()
        sh(self.root, "config", "--global", "--unset", "core.hooksPath")
        self.assertEqual(cli("update", "--dir", self.hooks)[0], 2)
        sh(self.root, "config", "--global", "core.hooksPath", os.path.join(self.root, "other"))
        self.assertEqual(cli("update", "--dir", self.hooks)[0], 2)
        self.assertEqual(before, self.snap())

    def test_failed_swap_restores_old_folder(self):
        self.switch_on()
        victim = os.path.join(self.hooks, "lib", "house_pre_commit.py")
        write(victim, read(victim) + "# old\n")
        before = self.snap()
        real = os.rename
        calls = []

        def flaky(a, b, *x, **k):
            calls.append(a)
            if len(calls) == 2:   # the second rename: new -> live
                raise OSError("simulated")
            return real(a, b, *x, **k)
        with mock.patch.object(gsh.os, "rename", flaky):
            code, _, err = cli("update", "--dir", self.hooks)
        self.assertEqual(code, 2, err)
        self.assertEqual(before, self.snap())
        self.assertEqual(self.leftovers(), [])


if __name__ == "__main__":
    unittest.main()
