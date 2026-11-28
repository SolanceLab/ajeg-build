# build-kit — Copyright (c) 2026 House of Solance. PolyForm Noncommercial 1.0.0. Required Notice: Copyright (c) 2026 House of Solance (https://github.com/SolanceLab)
# solance-house — Copyright (c) 2026 House of Solance. PolyForm Noncommercial 1.0.0. Required Notice: Copyright (c) 2026 House of Solance (https://github.com/SolanceLab)
"""Tests for install_sign_hook.py. Tmp git repos and a fake notice tool; no real repo is touched."""
import contextlib
import io
import os
import shutil
import subprocess
import sys
import tempfile
import unittest
from unittest import mock

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import install_sign_hook  # noqa: E402
import ship_rail_sigcheck as sc  # noqa: E402

FAKE_TOOL = r'''
import fnmatch, os, subprocess, sys
D = os.path.dirname(os.path.abspath(__file__))
def tracked(d):
    out = subprocess.run(["git", "-C", d, "ls-files"], capture_output=True, text=True).stdout
    skip = subprocess.run(["git", "-C", d, "rev-parse", "--git-path", "info/solance-mark"],
                          capture_output=True, text=True).stdout.strip()
    skip = os.path.join(d, skip)
    pats = open(skip).read().split() if os.path.isfile(skip) else []
    return [f for f in out.split("\n") if f.endswith(".py") and not any(fnmatch.fnmatch(f, p) for p in pats)]
cmd, d = sys.argv[1], sys.argv[2]
if cmd == "apply":
    if os.path.exists(os.path.join(D, "apply_fail")):
        print("apply exploded", file=sys.stderr); sys.exit(3)
    notice = sys.argv[sys.argv.index("--notice") + 1]
    for f in tracked(d):
        p = os.path.join(d, f)
        text = open(p).read()
        head = text.split("\n")[:2]
        if ("# " + notice) not in head:
            lines = text.split("\n")
            at = 1 if lines[0].startswith("#!") else 0
            lines.insert(at, "# " + notice)
            open(p, "w").write("\n".join(lines))
elif cmd == "verify":
    bad = [f for f in tracked(d) if "# NOTICE" not in open(os.path.join(d, f)).read().split("\n")[:2]]
    if bad or os.path.exists(os.path.join(D, "verify_fail")):
        print("NOT signed: %s" % bad); sys.exit(1)
    print("signature intact")
'''


def sh(repo, *a, check=True, env=None):
    return subprocess.run(["git", "-C", repo] + list(a), check=check, capture_output=True, text=True, env=env)


def write(path, text):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "w", encoding="utf-8") as f:
        f.write(text)


def read(path):
    with open(path, encoding="utf-8") as f:
        return f.read()


class HookCase(unittest.TestCase):
    def setUp(self):
        self.root = tempfile.mkdtemp(prefix="signhook-test-")
        self.addCleanup(shutil.rmtree, self.root, True)
        self.tooldir = os.path.join(self.root, "tool")
        self.tool = os.path.join(self.tooldir, "fake-mark.py")
        write(self.tool, FAKE_TOOL)
        # the owner's real global git config (core.hooksPath once the global hook is on) must not reach these tests
        gcfg = os.path.join(self.root, "gitconfig-empty")
        write(gcfg, "")
        p = mock.patch.dict(os.environ, {"SHIP_RAIL_SOLANCE_MARK": self.tool, "GIT_CONFIG_GLOBAL": gcfg})
        p.start()
        self.addCleanup(p.stop)
        self.repo = os.path.join(self.root, "repo")
        subprocess.run(["git", "init", "-q", "-b", "main", self.repo], check=True)
        sh(self.repo, "config", "user.name", "T")
        sh(self.repo, "config", "user.email", "t@example.com")
        write(os.path.join(self.repo, "base.py"), "# NOTICE\nbase = 1\n")
        sh(self.repo, "add", "-A")
        sh(self.repo, "commit", "-q", "-m", "base")

    def install(self, *extra, repo=None):
        buf, err = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(buf), contextlib.redirect_stderr(err):
            code = install_sign_hook.main([repo or self.repo] + list(extra))
        return code, buf.getvalue() + err.getvalue()

    def hook_path(self):
        return os.path.join(self.repo, ".git", "hooks", "pre-commit")

    def put(self, rel, text):
        write(os.path.join(self.repo, rel), text)

    def commit(self, msg="c", repo=None, check=False):
        return sh(repo or self.repo, "commit", "-q", "-m", msg, check=check)

    def blob(self, rel, ref="HEAD"):
        return sh(self.repo, "show", "%s:%s" % (ref, rel)).stdout


class TestInstall(HookCase):
    def test_install_writes_executable_marked_hook(self):
        code, _ = self.install("--notice", "NOTICE")
        self.assertEqual(code, 0)
        self.assertTrue(os.access(self.hook_path(), os.X_OK))
        self.assertEqual(read(self.hook_path()).splitlines()[1], "# ship-rail sign hook v2")
        self.assertEqual(read(os.path.join(self.repo, ".git", "info", "solance-mark-notice")).strip(), "NOTICE")

    def test_refuses_foreign_hook(self):
        write(self.hook_path(), "#!/bin/sh\necho mine\n")
        code, _ = self.install("--notice", "NOTICE")
        self.assertEqual(code, 2)
        self.assertIn("echo mine", read(self.hook_path()))

    def test_replaces_its_own_hook(self):
        self.install("--notice", "NOTICE")
        write(self.hook_path(), "#!/usr/bin/env python3\n# ship-rail sign hook\nold\n")
        code, _ = self.install()  # notice comes from the saved file
        self.assertEqual(code, 0)
        self.assertNotIn("\nold\n", read(self.hook_path()))

    def test_uninstall_removes_only_its_own(self):
        self.install("--notice", "NOTICE")
        self.assertEqual(self.install("--uninstall")[0], 0)
        self.assertFalse(os.path.exists(self.hook_path()))
        write(self.hook_path(), "#!/bin/sh\n")
        self.assertEqual(self.install("--uninstall")[0], 2)
        self.assertTrue(os.path.exists(self.hook_path()))

    def test_check(self):
        self.assertEqual(self.install("--check")[0], 1)
        self.install("--notice", "NOTICE")
        self.assertEqual(self.install("--check")[0], 0)
        os.chmod(self.hook_path(), 0o644)
        self.assertEqual(self.install("--check")[0], 1)

    def test_check_requires_exact_hook_text(self):
        self.install("--notice", "NOTICE")
        self.assertEqual(self.install("--check")[0], 0)
        pre = self.hook_path()
        msg = os.path.join(self.repo, ".git", "hooks", "commit-msg")
        good = read(pre)
        write(pre, good + "exit 0\n")
        code, text = self.install("--check")
        self.assertEqual(code, 1)
        self.assertIn("hook was modified or outdated, reinstall", text)
        write(pre, good)
        self.assertEqual(self.install("--check")[0], 0)
        write(msg, read(msg).replace("sys.exit(main())", "sys.exit(0)"))
        os.chmod(msg, 0o755)
        code, text = self.install("--check")
        self.assertEqual(code, 1)
        self.assertIn("commit-msg", text)

    def test_check_flags_outdated_marker_with_ours_body(self):
        self.install("--notice", "NOTICE")
        write(self.hook_path(), read(self.hook_path()).replace("sign hook v2", "sign hook v1"))
        os.chmod(self.hook_path(), 0o755)
        self.assertEqual(self.install("--check")[0], 1)

    def test_no_notice_is_exit_two(self):
        code, text = self.install()
        self.assertEqual(code, 2)
        self.assertIn("no notice", text)
        self.assertFalse(os.path.exists(self.hook_path()))

    def test_save_notice_writes_only_the_notice(self):
        code, _ = self.install("--save-notice", "NOTICE")
        self.assertEqual(code, 0)
        self.assertEqual(read(os.path.join(self.repo, ".git", "info", "solance-mark-notice")).strip(), "NOTICE")
        self.assertFalse(os.path.exists(self.hook_path()))
        self.assertEqual(self.install("--save-notice", "  ")[0], 2)

    def test_missing_notice_refusal_names_the_save_notice_command(self):
        self.install("--notice", "NOTICE")
        os.remove(os.path.join(self.repo, ".git", "info", "solance-mark-notice"))
        self.put("a.py", "x = 1\n")
        sh(self.repo, "add", "-A")
        res = self.commit()
        self.assertNotEqual(res.returncode, 0)
        self.assertIn("--save-notice", res.stderr)
        self.install("--save-notice", "NOTICE")
        self.assertEqual(self.commit().returncode, 0)

    def test_check_reports_outdated_hook(self):
        self.install("--notice", "NOTICE")
        for name in ("pre-commit", "commit-msg"):
            h = os.path.join(self.repo, ".git", "hooks", name)
            write(h, "#!/usr/bin/env python3\n# ship-rail sign hook\nold\n")
            os.chmod(h, 0o755)
        code, text = self.install("--check")
        self.assertEqual(code, 1)
        self.assertIn("outdated hook, reinstall", text)
        self.assertEqual(self.install()[0], 0)  # reinstalling replaces the old marker
        self.assertEqual(self.install("--check")[0], 0)

    def test_global_hooks_path_refused_unless_forced(self):
        outside = os.path.join(self.root, "global-hooks")
        os.makedirs(outside)
        sh(self.repo, "config", "core.hooksPath", outside)
        code, text = self.install("--notice", "NOTICE")
        self.assertEqual(code, 2)
        self.assertIn("core.hooksPath", text)
        self.assertEqual(os.listdir(outside), [])
        code, _ = self.install("--notice", "NOTICE", "--force-global")
        self.assertEqual(code, 0)
        self.assertTrue(os.path.exists(os.path.join(outside, "pre-commit")))

    def test_hooks_path_inside_repo_is_fine(self):
        sh(self.repo, "config", "core.hooksPath", ".githooks")
        self.assertEqual(self.install("--notice", "NOTICE")[0], 0)
        self.assertTrue(os.path.exists(os.path.join(self.repo, ".githooks", "pre-commit")))

    def test_not_a_repo_is_exit_two(self):
        self.assertEqual(self.install("--notice", "N", repo=self.root)[0], 2)


class TestHookBehaviour(HookCase):
    def setUp(self):
        super().setUp()
        self.assertEqual(self.install("--notice", "NOTICE")[0], 0)

    def test_unsigned_new_file_is_committed_signed(self):
        self.put("new.py", "x = 1\n")
        sh(self.repo, "add", "new.py")
        self.assertEqual(self.commit(check=True).returncode, 0)
        self.assertEqual(self.blob("new.py"), "# NOTICE\nx = 1\n")
        self.assertEqual(read(os.path.join(self.repo, "new.py")), self.blob("new.py"))

    def test_already_signed_file_commits_unchanged(self):
        self.put("ok.py", "# NOTICE\ny = 2\n")
        sh(self.repo, "add", "ok.py")
        self.assertEqual(self.commit().returncode, 0)
        self.assertEqual(self.blob("ok.py"), "# NOTICE\ny = 2\n")

    def test_skip_listed_file_committed_untouched(self):
        write(os.path.join(self.repo, ".git", "info", "solance-mark"), "vendor_*.py\n")
        self.put("vendor_lib.py", "z = 3\n")
        sh(self.repo, "add", "vendor_lib.py")
        self.assertEqual(self.commit().returncode, 0)
        self.assertEqual(self.blob("vendor_lib.py"), "z = 3\n")

    def test_staged_file_with_unstaged_changes_is_refused(self):
        self.put("new.py", "x = 1\n")
        sh(self.repo, "add", "new.py")
        self.put("new.py", "x = 1\nmore = 2\n")
        r = self.commit()
        self.assertNotEqual(r.returncode, 0)
        self.assertIn("unstaged", r.stderr)
        self.assertEqual(sh(self.repo, "rev-list", "--count", "HEAD").stdout.strip(), "1")

    def test_apply_failure_refuses_commit(self):
        write(os.path.join(self.tooldir, "apply_fail"), "1")
        self.put("new.py", "x = 1\n")
        sh(self.repo, "add", "new.py")
        r = self.commit()
        self.assertNotEqual(r.returncode, 0)
        self.assertIn("apply exploded", r.stderr)

    def test_verify_failure_refuses_commit(self):
        write(os.path.join(self.tooldir, "verify_fail"), "1")
        self.put("new.py", "x = 1\n")
        sh(self.repo, "add", "new.py")
        r = self.commit()
        self.assertNotEqual(r.returncode, 0)
        self.assertIn("does not verify", r.stderr)
        self.assertEqual(sh(self.repo, "rev-list", "--count", "HEAD").stdout.strip(), "1")

    def test_missing_tool_refuses_commit(self):
        self.put("new.py", "x = 1\n")
        sh(self.repo, "add", "new.py")
        with mock.patch.dict(os.environ, {"SHIP_RAIL_SOLANCE_MARK": os.path.join(self.root, "nope.py")}):
            r = self.commit()
        self.assertNotEqual(r.returncode, 0)

    def messy(self):
        """A repo with older unsigned files committed (hook off), a modified unsigned tracked file,
        an untracked file and an ignored file: everything the hook must leave alone."""
        os.remove(self.hook_path())
        os.remove(os.path.join(self.repo, ".git", "hooks", "commit-msg"))
        self.put("old.py", "w = 0\n")
        self.put("sub/older.py", "v = 0\n")
        self.put(".gitignore", "ignored.py\n")
        sh(self.repo, "add", "-A")
        self.commit("old")
        self.install("--notice", "NOTICE")
        self.put("old.py", "w = 0\nedited = 1\n")          # tracked, unsigned, modified, not staged
        self.put("untracked.py", "u = 1\n")
        self.put("ignored.py", "i = 1\n")

    def snapshot(self):
        """sha256 of every file in the working tree (not .git) except the given staged ones, plus git status."""
        import hashlib
        out = {}
        for d, dirs, files in os.walk(self.repo):
            dirs[:] = [x for x in dirs if x != ".git"]
            for f in files:
                path = os.path.join(d, f)
                with open(path, "rb") as fh:
                    out[os.path.relpath(path, self.repo)] = hashlib.sha256(fh.read()).hexdigest()
        return out

    def test_unsigned_files_elsewhere_do_not_block_or_get_stamped(self):
        # the 23 Nov 14:52 rollback: older unsigned files made every commit refuse and got notice lines stamped
        self.messy()
        self.put("new.py", "x = 1\n")
        sh(self.repo, "add", "new.py")
        before = self.snapshot()
        r = self.commit()
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual(self.blob("new.py"), "# NOTICE\nx = 1\n")
        after = self.snapshot()
        self.assertEqual(after.pop("new.py"), self.sha("# NOTICE\nx = 1\n"))
        before.pop("new.py")
        self.assertEqual(before, after)                      # every other file byte-identical
        self.assertEqual(sh(self.repo, "status", "--porcelain").stdout.splitlines(),
                         [" M old.py", "?? untracked.py"])
        self.assertEqual(self.blob("old.py"), "w = 0\n")      # old versions stay as committed

    def others_status(self):
        return [l for l in sh(self.repo, "status", "--porcelain").stdout.splitlines() if "new.py" not in l]

    def sha(self, text):
        import hashlib
        return hashlib.sha256(text.encode()).hexdigest()

    def test_refused_commit_leaves_unstaged_files_byte_identical(self):
        self.messy()
        self.put("new.py", "x = 1\n")
        sh(self.repo, "add", "new.py")
        before = self.snapshot()
        for msg in ("add a signature", None):
            if msg is None:                                   # then a refusal by the verify step
                write(os.path.join(self.tooldir, "verify_fail"), "1")
                msg = "plain"
            status = self.others_status()
            r = self.commit(msg)
            self.assertNotEqual(r.returncode, 0)
            after = self.snapshot()
            self.assertEqual({k: v for k, v in after.items() if k != "new.py"},
                             {k: v for k, v in before.items() if k != "new.py"})
            self.assertEqual(self.others_status(), status)
        self.assertEqual(sh(self.repo, "rev-list", "--count", "HEAD").stdout.strip(), "2")

    def test_only_staged_files_are_signed_when_several_exist(self):
        self.messy()
        self.put("b.py", "b = 1\n")
        self.put("c.py", "c = 1\n")
        sh(self.repo, "add", "b.py")
        r = self.commit()
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual(read(os.path.join(self.repo, "c.py")), "c = 1\n")
        self.assertEqual(self.blob("b.py"), "# NOTICE\nb = 1\n")

    def test_symlink_replaced_by_source_file_is_signed(self):
        # git status T: a tracked link turned into a regular .py must not skip signing
        os.symlink("base.py", os.path.join(self.repo, "link.py"))
        sh(self.repo, "add", "link.py")
        sh(self.repo, "commit", "-q", "-m", "link")
        self.assertEqual(self.install()[0], 0)
        os.remove(os.path.join(self.repo, "link.py"))
        self.put("link.py", "y = 2\n")
        self.put("other.py", "z = 3\n")
        sh(self.repo, "add", "link.py")
        self.assertIn("T\tlink.py", sh(self.repo, "diff", "--cached", "--name-status").stdout)
        r = self.commit()                                     # the T file alone
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual(self.blob("link.py"), "# NOTICE\ny = 2\n")
        os.remove(os.path.join(self.repo, "link.py"))
        os.symlink("base.py", os.path.join(self.repo, "link.py"))
        sh(self.repo, "add", "link.py")
        sh(self.repo, "commit", "-q", "-m", "back to link")
        os.remove(os.path.join(self.repo, "link.py"))         # T beside an ordinary edit
        self.put("link.py", "y = 3\n")
        self.put("other.py", "z = 4\n")
        sh(self.repo, "add", "link.py", "other.py")
        r = self.commit()
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual(self.blob("link.py"), "# NOTICE\ny = 3\n")
        self.assertEqual(self.blob("other.py"), "# NOTICE\nz = 4\n")

    def test_no_staged_files_exits_zero(self):
        r = sh(self.repo, "commit", "-q", "--allow-empty", "-m", "empty", check=False)
        self.assertEqual(r.returncode, 0, r.stderr)

    def test_hook_works_from_a_worktree(self):
        wt = os.path.join(self.root, "wt")
        sh(self.repo, "worktree", "add", "-q", "-b", "side", wt)
        write(os.path.join(wt, "wt.py"), "v = 1\n")
        sh(wt, "add", "wt.py")
        r = sh(wt, "commit", "-q", "-m", "wt", check=False)
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual(sh(wt, "show", "HEAD:wt.py").stdout, "# NOTICE\nv = 1\n")
        # installing from the worktree path finds the same shared hook
        self.assertEqual(self.install("--check", repo=wt)[0], 0)

    def test_history_never_holds_an_unsigned_version(self):
        for name in ("a.py", "b.py"):
            self.put(name, "n = 1\n")
            sh(self.repo, "add", name)
            self.assertEqual(self.commit(name).returncode, 0)
        self.put("a.py", "# NOTICE\nn = 2\n")
        sh(self.repo, "add", "a.py")
        self.assertEqual(self.commit("edit").returncode, 0)
        for sha in sh(self.repo, "rev-list", "HEAD").stdout.split():
            for f in sh(self.repo, "ls-tree", "-r", "--name-only", sha).stdout.split():
                if f.endswith(".py"):
                    self.assertTrue(self.blob(f, sha).startswith("# NOTICE\n"), "%s at %s" % (f, sha[:7]))


class TestRefusals(HookCase):
    def setUp(self):
        super().setUp()
        self.assertEqual(self.install("--notice", "NOTICE")[0], 0)
        self.put("base.py", "# NOTICE\nb = 2\na = 1\n")
        sh(self.repo, "add", "base.py")
        self.assertEqual(self.commit("rework").returncode, 0)

    def stage_commit(self, rel, text, msg="c"):
        self.put(rel, text)
        sh(self.repo, "add", rel)
        return self.commit(msg)

    def count(self):
        return sh(self.repo, "rev-list", "--count", "HEAD").stdout.strip()

    def test_reorder_only_is_refused(self):
        before = self.count()
        r = self.stage_commit("base.py", "# NOTICE\na = 1\nb = 2\n")
        self.assertNotEqual(r.returncode, 0)
        self.assertIn("signature work only", r.stderr)
        self.assertIn("base.py", r.stderr)
        self.assertEqual(self.count(), before)

    def test_notice_only_addition_is_refused(self):
        # unsigned at HEAD, then staged signed with no other change
        write(os.path.join(self.repo, ".git", "info", "solance-mark"), "legacy.py\n")
        self.assertEqual(self.stage_commit("legacy.py", "k = 1\n").returncode, 0)
        os.remove(os.path.join(self.repo, ".git", "info", "solance-mark"))
        self.put("legacy.py", "# NOTICE\nk = 1\n")
        sh(self.repo, "add", "legacy.py")
        r = self.commit()
        self.assertNotEqual(r.returncode, 0)
        self.assertIn("signature work only", r.stderr)

    def test_notice_under_shebang_only_is_refused(self):
        # the notice sits on line 2 under the shebang: still signature work only
        write(os.path.join(self.repo, ".git", "info", "solance-mark"), "legacy.py\n")
        self.assertEqual(self.stage_commit("legacy.py", "#!/usr/bin/env python3\nk = 1\n").returncode, 0)
        os.remove(os.path.join(self.repo, ".git", "info", "solance-mark"))
        self.put("legacy.py", "#!/usr/bin/env python3\n# NOTICE\nk = 1\n")
        sh(self.repo, "add", "legacy.py")
        r = self.commit()
        self.assertNotEqual(r.returncode, 0)
        self.assertIn("signature work only", r.stderr)

    def test_rename_plus_notice_only_is_refused(self):
        body = "".join("v%d = %d\n" % (i, i) for i in range(8))
        write(os.path.join(self.repo, ".git", "info", "solance-mark"), "legacy.py\n")
        self.assertEqual(self.stage_commit("legacy.py", body).returncode, 0)
        os.remove(os.path.join(self.repo, ".git", "info", "solance-mark"))
        sh(self.repo, "mv", "legacy.py", "moved.py")
        r = self.commit()
        self.assertNotEqual(r.returncode, 0)
        self.assertIn("signature work only", r.stderr)
        self.assertIn("moved.py", r.stderr)

    def test_rename_with_real_change_passes(self):
        body = "".join("v%d = %d\n" % (i, i) for i in range(8))
        write(os.path.join(self.repo, ".git", "info", "solance-mark"), "legacy.py\n")
        self.assertEqual(self.stage_commit("legacy.py", body).returncode, 0)
        os.remove(os.path.join(self.repo, ".git", "info", "solance-mark"))
        sh(self.repo, "mv", "legacy.py", "moved.py")
        write(os.path.join(self.repo, "moved.py"), body + "extra = 1\n")
        sh(self.repo, "add", "moved.py")
        r = self.commit()
        self.assertEqual(r.returncode, 0, r.stderr)

    def test_export_ignore_file_is_in_the_verified_export(self):
        # the verified export must hold export-ignore files too (and skip-worktree ones)
        tool = os.path.join(self.root, "needs-hidden.py")
        write(tool, "import os, sys\n"
                    "if sys.argv[1] == 'verify':\n"
                    "    ok = os.path.isfile(os.path.join(sys.argv[2], 'hidden.py'))\n"
                    "    print('signature intact' if ok else 'hidden.py missing from export')\n"
                    "    sys.exit(0 if ok else 1)\n")
        write(os.path.join(self.repo, ".gitattributes"), "hidden.py export-ignore\n")
        self.put("hidden.py", "h = 1\n")
        sh(self.repo, "add", ".gitattributes", "hidden.py")
        with mock.patch.dict(os.environ, {"SHIP_RAIL_SOLANCE_MARK": tool}):
            r = self.commit()
        self.assertEqual(r.returncode, 0, r.stderr)

    def test_real_change_with_notice_passes(self):
        write(os.path.join(self.repo, ".git", "info", "solance-mark"), "legacy.py\n")
        self.assertEqual(self.stage_commit("legacy.py", "k = 1\n").returncode, 0)
        os.remove(os.path.join(self.repo, ".git", "info", "solance-mark"))
        r = self.stage_commit("legacy.py", "k = 2\n")  # unsigned at HEAD, real change, signed by the hook
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual(self.blob("legacy.py"), "# NOTICE\nk = 2\n")

    def test_real_change_to_signed_file_passes(self):
        r = self.stage_commit("base.py", "# NOTICE\nb = 2\na = 1\nc = 3\n")
        self.assertEqual(r.returncode, 0, r.stderr)

    def test_new_file_passes(self):
        self.assertEqual(self.stage_commit("fresh.py", "f = 1\n").returncode, 0)

    def test_signed_at_head_staged_unsigned_ends_signed_or_refused(self):
        # staged without its notice and otherwise unchanged: the hook signs it back,
        # leaving nothing but signature work, so the commit is refused
        before = self.count()
        r = self.stage_commit("base.py", "b = 2\na = 1\n")
        self.assertNotEqual(r.returncode, 0)
        self.assertIn("signature work only", r.stderr)
        self.assertEqual(self.count(), before)
        self.assertTrue(self.blob("base.py").startswith("# NOTICE\n"))

    def test_signed_at_head_staged_unsigned_with_real_change_commits_signed(self):
        r = self.stage_commit("base.py", "b = 2\na = 1\nz = 0\n")
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual(self.blob("base.py"), "# NOTICE\nb = 2\na = 1\nz = 0\n")

    def test_verify_failure_names_the_file(self):
        write(os.path.join(self.tooldir, "verify_fail"), "1")
        r = self.stage_commit("new.py", "x = 1\n")
        self.assertNotEqual(r.returncode, 0)
        self.assertIn("does not verify", r.stderr)

    def test_skip_listed_file_exempt_from_signature_only(self):
        write(os.path.join(self.repo, ".git", "info", "solance-mark"), "vendor.py\n")
        self.assertEqual(self.stage_commit("vendor.py", "# NOTICE\nb = 2\na = 1\n").returncode, 0)
        r = self.stage_commit("vendor.py", "# NOTICE\na = 1\nb = 2\n")
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual(self.blob("vendor.py"), "# NOTICE\na = 1\nb = 2\n")

    def test_eol_crlf_file_stays_crlf_on_disk_and_is_signed_in_the_index(self):
        self.put(".gitattributes", "*.py text eol=crlf\n")
        sh(self.repo, "add", ".gitattributes")
        with open(os.path.join(self.repo, "w.py"), "wb") as f:
            f.write(b"x = 1\r\ny = 2\r\n")
        sh(self.repo, "add", "w.py")
        r = self.commit()
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual(self.blob("w.py"), "# NOTICE\nx = 1\ny = 2\n")      # LF in the repository
        with open(os.path.join(self.repo, "w.py"), "rb") as f:
            self.assertEqual(f.read(), b"# NOTICE\r\nx = 1\r\ny = 2\r\n")  # CRLF on disk
        self.assertEqual(sh(self.repo, "status", "--porcelain").stdout.strip(), "")

    def test_working_tree_encoding_file_is_signed_and_stays_in_its_encoding(self):
        self.put(".gitattributes", "*.py text working-tree-encoding=UTF-16LE eol=lf\n")
        sh(self.repo, "add", ".gitattributes")
        with open(os.path.join(self.repo, "u.py"), "wb") as f:
            f.write("x = 1\n".encode("utf-16-le"))
        sh(self.repo, "add", "u.py")
        r = self.commit()
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual(self.blob("u.py"), "# NOTICE\nx = 1\n")
        with open(os.path.join(self.repo, "u.py"), "rb") as f:
            self.assertEqual(f.read(), "# NOTICE\nx = 1\n".encode("utf-16-le"))
        self.assertEqual(sh(self.repo, "status", "--porcelain").stdout.strip(), "")


class TestCommitMsgHook(HookCase):
    def setUp(self):
        super().setUp()
        self.assertEqual(self.install("--notice", "NOTICE")[0], 0)

    def msg_commit(self, msg):
        return sh(self.repo, "commit", "-q", "--allow-empty", "-m", msg, check=False)

    def test_each_forbidden_word_is_refused(self):
        for w in ("sign", "signed", "signing", "signature", "signatures", "watermark",
                  "solance-mark", "solance_mark", "Signed the files", "SIGNATURE"):
            r = self.msg_commit("fix: %s" % w)
            self.assertNotEqual(r.returncode, 0, w)
            self.assertIn("code protection", r.stderr)

    def test_more_forbidden_words_refused(self):
        for w in ("signs", "unsigned", "unsign", "signer", "solance mark", "Solance  Mark",
                  "solance-mark", "watermarked", "watermarking"):
            r = self.msg_commit("fix: %s" % w)
            self.assertNotEqual(r.returncode, 0, w)

    def test_design_assign_resign_are_accepted(self):
        for w in ("design", "assign", "resign", "assignment", "designer", "landmark", "bookmark",
                  "mark", "mark the todo"):
            r = self.msg_commit("tidy %s" % w)
            self.assertEqual(r.returncode, 0, "%s: %s" % (w, r.stderr))

    def test_signed_off_by_trailer_accepted(self):
        r = self.msg_commit("tidy\n\nSigned-off-by: T <t@example.com>")
        self.assertEqual(r.returncode, 0, r.stderr)
        r = self.msg_commit("tidy\n\nsigned-off-by: T <t@example.com>")
        self.assertEqual(r.returncode, 0, r.stderr)

    def test_comment_lines_ignored(self):
        msgfile = os.path.join(self.root, "msg")
        write(msgfile, "tidy\n# signature in a comment\n")
        r = sh(self.repo, "commit", "-q", "--allow-empty", "--cleanup=verbatim", "-F", msgfile, check=False)
        self.assertEqual(r.returncode, 0, r.stderr)

    def test_custom_comment_char_is_honoured(self):
        sh(self.repo, "config", "core.commentChar", ";")
        msgfile = os.path.join(self.root, "msg")
        write(msgfile, "tidy\n; signature in a comment\n")
        r = sh(self.repo, "commit", "-q", "--allow-empty", "--cleanup=verbatim", "-F", msgfile, check=False)
        self.assertEqual(r.returncode, 0, r.stderr)
        write(msgfile, "tidy\n# signature is real content here\n")
        r = sh(self.repo, "commit", "-q", "--allow-empty", "--cleanup=verbatim", "-F", msgfile, check=False)
        self.assertNotEqual(r.returncode, 0)

    def test_signed_off_by_without_email_is_not_skipped(self):
        r = self.msg_commit("tidy\n\nSigned-off-by: watermark bot")
        self.assertNotEqual(r.returncode, 0)

    def test_both_hooks_marked_checked_and_uninstalled(self):
        cm = os.path.join(self.repo, ".git", "hooks", "commit-msg")
        self.assertEqual(read(cm).splitlines()[1], "# ship-rail sign hook v2")
        self.assertTrue(os.access(cm, os.X_OK))
        self.assertEqual(self.install("--check")[0], 0)
        os.chmod(cm, 0o644)
        self.assertEqual(self.install("--check")[0], 1)
        os.chmod(cm, 0o755)
        self.assertEqual(self.install("--uninstall")[0], 0)
        self.assertFalse(os.path.exists(cm))
        self.assertFalse(os.path.exists(self.hook_path()))

    def test_foreign_commit_msg_hook_refused(self):
        self.install("--uninstall")
        write(os.path.join(self.repo, ".git", "hooks", "commit-msg"), "#!/bin/sh\nexit 0\n")
        code, _ = self.install("--notice", "NOTICE")
        self.assertEqual(code, 2)
        self.assertFalse(os.path.exists(self.hook_path()))
        self.assertEqual(self.install("--uninstall")[0], 2)
        self.assertTrue(os.path.exists(os.path.join(self.repo, ".git", "hooks", "commit-msg")))


class TestSigcheck(unittest.TestCase):
    def test_strip_drops_notice_line_and_sorts(self):
        self.assertEqual(sc.strip("# House of Solance\nb\na\n"), ["a", "b"])
        self.assertEqual(sc.strip("b\na\n"), ["a", "b"])
        self.assertEqual(sc.strip("# NOTICE here\nb\n", sc.notice_markers("NOTICE here")), ["b"])

    def test_signature_only(self):
        self.assertTrue(sc.signature_only("# Copyright (c) X\na\nb\n", "a\nb\n"))
        self.assertTrue(sc.signature_only("b\na\n", "a\nb\n"))
        self.assertFalse(sc.signature_only("a\nb\n", "a\nb\n"))
        self.assertFalse(sc.signature_only("# Copyright (c) X\na\nc\n", "a\nb\n"))

    def test_forbidden_message(self):
        self.assertTrue(sc.forbidden_message("add signature"))
        self.assertTrue(sc.forbidden_message("a\n\nbody mentions Watermark"))
        for ok in ("design", "assign it", "resign", "x\n# sign\nSigned-off-by: A <a@example.com>"):
            self.assertFalse(sc.forbidden_message(ok), ok)

    def test_strip_notice_on_line_two_under_shebang(self):
        self.assertEqual(sc.strip("#!/usr/bin/env python3\n# House of Solance\nb\n"),
                         ["#!/usr/bin/env python3", "b"])
        self.assertTrue(sc.signature_only("#!/usr/bin/env python3\n# Copyright (c) X\na\n",
                                          "#!/usr/bin/env python3\na\n"))
        self.assertFalse(sc.signature_only("#!/usr/bin/env python3\n# Copyright (c) X\na\nb\n",
                                           "#!/usr/bin/env python3\na\n"))

    def test_js_brace_reorder_is_signature_only(self):
        old = "import { b, a } from './x'\nexport { d, c }\nrun()\n"
        new = "// House of Solance\nimport { a, b } from './x'\nexport { c, d }\nrun()\n"
        self.assertTrue(sc.signature_only(new, old, sc.DEFAULT_MARKERS, "app.ts"))
        self.assertFalse(sc.signature_only(new, old, sc.DEFAULT_MARKERS, "app.py"))
        self.assertFalse(sc.signature_only(new + "more()\n", old, sc.DEFAULT_MARKERS, "app.ts"))
        # an object literal is not an import list
        self.assertFalse(sc.signature_only("const o = { b, a }\n", "const o = { a, b }\n",
                                           sc.DEFAULT_MARKERS, "app.ts"))

    def test_committed_messages_keep_hash_lines(self):
        self.assertFalse(sc.forbidden_message("x\n# signature pass"))
        self.assertTrue(sc.forbidden_message("x\n# signature pass", committed=True))
        self.assertFalse(sc.forbidden_message("x\n; signature", comment_char=";"))
        self.assertTrue(sc.forbidden_message("x\nSigned-off-by: watermark bot"))
        self.assertTrue(sc.forbidden_message("x\nSigned-off-by: watermark bot", committed=True))
        self.assertFalse(sc.forbidden_message("x\nSigned-off-by: Ann <a@b.io>", committed=True))

    def test_forbidden_word_family(self):
        for w in ("signs", "unsigned", "unsign", "signatures", "signer", "solance mark",
                  "solance-mark", "solance_mark", "watermark", "watermarked", "watermarking"):
            self.assertTrue(sc.forbidden_message("a " + w + " b"), w)
        for w in ("design", "assign", "resign", "landmark", "bookmark", "mark"):
            self.assertFalse(sc.forbidden_message("a " + w + " b"), w)

    def test_skips(self):
        self.assertTrue(sc.is_skipped("lib/v.py", {"v.py"}))
        self.assertTrue(sc.is_skipped("lib/v.py", {"lib/v.py"}))
        self.assertFalse(sc.is_skipped("lib/w.py", {"v.py"}))


if __name__ == "__main__":
    unittest.main()
