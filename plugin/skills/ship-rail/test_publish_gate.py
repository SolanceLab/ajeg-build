# ajeg — Copyright (c) 2026 House of Solance. PolyForm Noncommercial 1.0.0. Required Notice: Copyright (c) 2026 House of Solance (https://github.com/SolanceLab)
# build-kit — Copyright (c) 2026 House of Solance. PolyForm Noncommercial 1.0.0. Required Notice: Copyright (c) 2026 House of Solance (https://github.com/SolanceLab)
# solance-house — Copyright (c) 2026 House of Solance. PolyForm Noncommercial 1.0.0. Required Notice: Copyright (c) 2026 House of Solance (https://github.com/SolanceLab)
"""Tests for publish_gate.py. Tmp git fixtures, a mock gh script, no network."""
import contextlib
import io
import json
import os
import shutil
import subprocess
import sys
import tempfile
import types
import unittest
from unittest import mock

# Fixture repos carry a SolanceLab remote; with this Mac's global git hook folder active they would be treated as House
# repos and refuse their own first commit. Fixtures read no global or system git config (fails the same way anywhere).
os.environ["GIT_CONFIG_GLOBAL"] = os.devnull
os.environ["GIT_CONFIG_NOSYSTEM"] = "1"

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import publish_gate  # noqa: E402


def setUpModule():
    # Scratch repos must not run this machine's own global git hooks (its push check reads the real signer
    # and stalled a test on 26 Nov); the gate under test is what these tests exercise, nothing else.
    patcher = mock.patch.dict(os.environ, {"GIT_CONFIG_GLOBAL": os.devnull, "GIT_CONFIG_NOSYSTEM": "1"})
    patcher.start()
    unittest.addModuleCleanup(patcher.stop)

MOCK_GH = r"""#!/bin/sh
D="$(dirname "$0")"
args="$*"
if [ -f "$D/gh_garbage" ]; then printf '\377\376garbage{'; exit 0; fi
case "$args" in
  *dependabot/alerts*)
    if [ -f "$D/alerts_fail" ]; then echo "HTTP 403: alerts disabled" >&2; exit 1; fi
    cat "$D/alerts.json";;
  "run list"*) cat "$D/runs.json";;
  *"/git/ref/tags/"*)
    ref=$(echo "$args" | sed 's|.*/git/ref/tags/\([^ ]*\).*|\1|')
    if [ -f "$D/tagref_$ref" ]; then cat "$D/tagref_$ref"; else echo "gh: Not Found (HTTP 404)" >&2; exit 1; fi;;
  *"/releases/tags/"*) ref=$(echo "$args" | sed 's|.*/releases/tags/\([^ ]*\).*|\1|'); cat "$D/release_$ref";;
  *"/tags"*) cat "$D/tags.json";;
  *"/git/trees/"*)
    sha=$(echo "$args" | sed 's|.*/git/trees/\([0-9a-f]*\).*|\1|')
    if [ -f "$D/tree_$sha" ]; then cat "$D/tree_$sha"; else python3 "$D/ghtree.py" tree "$(cat "$D/repo_path")"; fi;;
  *"/contents/"*)
    path=$(echo "$args" | sed 's|.*/contents/\([^?]*\)?ref=.*|\1|')
    python3 "$D/ghtree.py" blob "$(cat "$D/repo_path")" "$path";;
  *"/commits/"*) ref=$(echo "$args" | sed 's|.*/commits/\([^ ]*\).*|\1|'); cat "$D/commit_$ref";;
  *) echo "unmocked: $args" >&2; exit 1;;
esac
"""
SHA2 = "b" * 40
NOTICE = ("# Notices\n\nRequired Notice: Copyright (c) 2026 House of Solance "
          "(https://github.com/SolanceLab)\n\n## Third-party code\n\nNone.\n")
WORKFLOW = ("name: test\non:\n  push:\n    branches: [main]\njobs:\n  t:\n    steps:\n"
            "      - run: make test\n      - uses: gitleaks/gitleaks-action@v2\n")
TEMPLATE_README = "# ROOM\n\n## What it is\n\ntext\n\n## Licence\n\ntext\n"
SHA = "a" * 40


GH_TREE = r"""import json, os, sys
# a stand-in for GitHub's tree and contents API: serves the repo's WORKING TREE as the pinned commit
root = sys.argv[2]
if sys.argv[1] == "tree":
    out = []
    for cur, dirs, files in os.walk(root):
        dirs[:] = [d for d in dirs if d != ".git"]
        for n in dirs + files:
            p = os.path.join(cur, n)
            rel = os.path.relpath(p, root)
            if os.path.islink(p):
                out.append({"path": rel, "mode": "120000", "type": "blob"})
            elif os.path.isfile(p):
                out.append({"path": rel, "mode": "100644", "type": "blob"})
            elif os.path.isdir(p):
                out.append({"path": rel, "mode": "040000", "type": "tree"})
    print(json.dumps({"tree": out, "truncated": False}))
else:
    p = os.path.join(root, sys.argv[3])
    if not os.path.isfile(p) or os.path.islink(p):
        sys.exit(1)
    sys.stdout.write(open(p).read())
"""


def yes_line(repo="demo", tag="v1.0.0"):
    return '- 2026-11-15 · session: abc123 · project: %s · publish-yes %s %s · yes: Alex Example (17:22 "go")\n' % (repo, repo, tag)


def receipt_line(sha, scope="full", exit_code=0, dirty=False, cmd="make test", summary="OK"):
    return ("- 2026-11-26 10:00 \u00b7 session: abc123 \u00b7 project: demo \u00b7 receipt %s %s%s \u00b7 cmd: %s \u00b7 exit %d \u00b7 %s \u00b7 3s\n"
            % (scope, sha, "+dirty" if dirty else "", cmd, exit_code, summary))


def write(path, text):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "w", encoding="utf-8") as f:
        f.write(text)


def entry(ref="v1.0.0", sha=SHA, name="demo", path="plugin"):
    src = {"source": "git-subdir", "url": "https://github.com/SolanceLab/%s.git" % name,
           "path": path, "ref": ref, "sha": sha}
    if path is None:
        del src["path"]
    return {"name": name, "source": src}


class GateCase(unittest.TestCase):
    def setUp(self):
        self.root = tempfile.mkdtemp(prefix="gate-test-")
        r = self.root
        self.repo = os.path.join(r, "repo")
        self.tmpl = os.path.join(r, "template")
        self.mock = os.path.join(r, "mock")
        self.store = os.path.join(r, "store")
        write(os.path.join(self.tmpl, "LICENSE.md"), "PolyForm text\n")
        write(os.path.join(self.tmpl, "NOTICE.md"), NOTICE)
        write(os.path.join(self.tmpl, "README.md"), TEMPLATE_README)
        # mock gh
        gh = os.path.join(self.mock, "gh")
        write(gh, MOCK_GH)
        os.chmod(gh, 0o755)
        write(os.path.join(self.mock, "ghtree.py"), GH_TREE)
        write(os.path.join(self.mock, "repo_path"), self.repo)
        write(os.path.join(self.mock, "alerts.json"), "[]")
        write(os.path.join(self.mock, "runs.json"),
              json.dumps([{"name": "test", "conclusion": "success", "status": "completed", "headSha": SHA}]))
        write(os.path.join(self.mock, "tags.json"), json.dumps([{"name": "v1.0.0"}]))
        write(os.path.join(self.mock, "commit_v1.0.0"), SHA + "\n")
        write(os.path.join(self.mock, "release_v1.0.0"), json.dumps({"draft": False, "prerelease": False}))
        # fake release_check and solance-mark
        self.rc_code = os.path.join(r, "rc_code")
        write(self.rc_code, "0")
        write(os.path.join(r, "release_check.py"),
              "import sys\nc=int(open(%r).read())\n"
              "print('release ok' if c==0 else 'FAIL: layout broken\\nFAIL: no licence\\nFAIL: c\\nFAIL: d')\n"
              "sys.exit(c)\n" % self.rc_code)
        self.sig = os.path.join(r, "sig_text")
        write(self.sig, "signature intact")
        write(os.path.join(r, "solance-mark.py"), "print(open(%r).read())\n" % self.sig)
        # store
        for rel in (".claude-plugin/marketplace.json", ".agents/plugins/marketplace.json"):
            write(os.path.join(self.store, rel), json.dumps({"plugins": [entry()]}))
        for cmd in (["init", "-q", "-b", "main"], ["config", "user.name", "T"],
                    ["config", "user.email", "t@example.com"]):
            subprocess.run(["git", "-C", self.store] + cmd, check=True, capture_output=True)
        self.commit_store()
        self.build_repo()
        # the yes lives in the released repo's own DEVLOG, kept out of git (public-checkout practice)
        write(os.path.join(self.repo, ".git", "info", "exclude"), "DEVLOG.md\n")
        self.devlog = os.path.join(self.repo, "DEVLOG.md")
        write(self.devlog, yes_line())
        self.index = os.path.join(r, "index", "work-map.json")      # an index that maps nothing here: fallback applies
        write(self.index, json.dumps({"ships": []}))
        self.tip = subprocess.run(["git", "-C", self.repo, "rev-parse", "HEAD"], check=True,
                                  capture_output=True, text=True).stdout.strip()
        write(self.devlog, yes_line() + receipt_line(self.tip))
        write(os.path.join(self.mock, "runs.json"),
              json.dumps([{"name": "test", "conclusion": "success", "status": "completed",
                           "headSha": self.tip}]))
        write(os.path.join(r, "settings.json"), json.dumps({"owner_name": "Alex Example"}))   # yes_line() names Alex Example
        env = {
            "BUILD_KIT_SETTINGS": os.path.join(r, "settings.json"),
            "SHIP_RAIL_WORKSPACE": r, "SHIP_RAIL_TEMPLATE": self.tmpl,
            "SHIP_RAIL_RELEASE_CHECK": os.path.join(r, "release_check.py"),
            "SHIP_RAIL_SOLANCE_MARK": os.path.join(r, "solance-mark.py"),
            "WORK_MAP_CONFIG": self.index,
            "SHIP_RAIL_STORE": self.store, "SHIP_RAIL_GH": gh, "SHIP_RAIL_OWNER": "SolanceLab",
            "SHIP_RAIL_LSREMOTE": self.bare, "SHIP_RAIL_HOUSE_RULES": "1",
        }
        self.env = env
        p = mock.patch.dict(os.environ, env)
        p.start()
        self.addCleanup(p.stop)
        self.addCleanup(shutil.rmtree, self.root, True)

    # -- fixture helpers
    def commit_store(self):
        for cmd in (["add", "-A"], ["commit", "-q", "--allow-empty", "-m", "store"]):
            subprocess.run(["git", "-C", self.store] + cmd, check=True, capture_output=True)

    def git(self, *a):
        subprocess.run(["git", "-C", self.repo] + list(a), check=True, capture_output=True)

    def build_repo(self):
        rp = self.repo
        os.makedirs(rp)
        subprocess.run(["git", "init", "-q", "-b", "main", rp], check=True)
        self.git("config", "user.name", "T")
        self.git("config", "user.email", "t@example.com")
        self.git("remote", "add", "origin", "https://github.com/SolanceLab/demo.git")
        self.bare = os.path.join(self.root, "origin.git")
        subprocess.run(["git", "init", "-q", "--bare", self.bare], check=True)
        write(os.path.join(rp, "Makefile"), "test:\n\t@echo 'Ran 3 tests'; echo OK\n")
        write(os.path.join(rp, "LICENSE.md"), "PolyForm text\n")
        write(os.path.join(rp, "NOTICE.md"), NOTICE)
        write(os.path.join(rp, "README.md"), TEMPLATE_README)
        write(os.path.join(rp, "CHANGELOG.md"), "# Changelog\n\n## 1.0.0 - 2026-11-06\n\n- first\n")
        write(os.path.join(rp, "CONTRACT.md"), "contract\n")
        write(os.path.join(rp, "release.json"), json.dumps({"kind": "mcp-room"}))
        write(os.path.join(rp, "tests", "test_x.py"), "x = 1\n")
        write(os.path.join(rp, "plugin", ".claude-plugin", "plugin.json"), json.dumps({"name": "demo"}))
        write(os.path.join(rp, "plugin", ".codex-plugin", "plugin.json"),
              json.dumps({"name": "demo", "mcpServers": "./.mcp.json"}))
        write(os.path.join(rp, "plugin", ".mcp.json"), json.dumps({"mcpServers": {}}))
        write(os.path.join(rp, "stub", ".claude-plugin", "plugin.json"), json.dumps({"name": "demo"}))
        write(os.path.join(rp, ".github", "workflows", "test.yml"), WORKFLOW)
        write(os.path.join(rp, ".github", "dependabot.yml"), "version: 2\nupdates: []\n")
        self.commit("init")
        self.git("update-ref", "refs/remotes/origin/main", "HEAD")
        self.git("push", "-q", self.bare, "main")

    def commit(self, msg):
        self.git("add", "-A")
        self.git("commit", "-q", "-m", msg)

    def put(self, rel, text, commit=True):
        write(os.path.join(self.repo, rel), text)
        if commit:
            self.commit("edit " + rel)

    def drop(self, rel):
        p = os.path.join(self.repo, rel)
        shutil.rmtree(p) if os.path.isdir(p) else os.remove(p)
        self.commit("drop " + rel)

    def add_receipt(self, sha=None):
        sha = sha or subprocess.run(["git", "-C", self.repo, "rev-parse", "HEAD"], check=True,
                                    capture_output=True, text=True).stdout.strip()
        with open(self.devlog, "a", encoding="utf-8") as fh:
            fh.write(receipt_line(sha))

    def mockfile(self, name, text):
        write(os.path.join(self.mock, name), text)

    def gate(self, tag=None, store=False, after_release=False):
        argv = ([self.repo] + (["--tag", tag] if tag else []) + (["--store"] if store else [])
                + (["--after-release"] if after_release else []))
        buf = io.StringIO()
        with contextlib.redirect_stdout(buf):
            code = publish_gate.main(argv)
        return code, buf.getvalue()

    def line(self, text, label):
        for l in text.splitlines():
            if l[6:].startswith(label + ":"):
                return l
        self.fail("no line for %s in:\n%s" % (label, text))

    def assertStatus(self, text, label, status):
        l = self.line(text, label)
        self.assertTrue(l.startswith(status + "  "), l)

    def assertFails(self, label, **kw):
        code, text = self.gate(**kw)
        self.assertStatus(text, label, "FAIL")
        self.assertEqual(code, 1)
        return text

    def assertPasses(self, label, **kw):
        code, text = self.gate(**kw)
        self.assertStatus(text, label, "PASS")
        return text


class TestRepoChecks(GateCase):
    def test_all_green_exits_zero(self):
        code, text = self.gate(tag="v1.0.0", store=True)
        self.assertEqual(code, 0, text)
        self.assertNotIn("FAIL", text)
        self.assertIn("RESULT: PASS", text)

    def test_end_to_end_subprocess(self):
        env = dict(os.environ)
        cmd = [sys.executable, os.path.join(HERE, "publish_gate.py"), self.repo, "--tag", "v1.0.0", "--store"]
        r = subprocess.run(cmd, capture_output=True, text=True, env=env)
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertIn("PASS  clean-tree:", r.stdout)
        self.mockfile("runs.json", "[]")
        r = subprocess.run(cmd, capture_output=True, text=True, env=env)
        self.assertEqual(r.returncode, 1)
        self.assertIn("FAIL  ci-green:", r.stdout)
        self.assertIn("RESULT: FAIL", r.stdout)

    def test_usage_error_exits_two(self):
        with contextlib.redirect_stderr(io.StringIO()):
            self.assertEqual(publish_gate.main([self.root]), 2)

    def test_dirty_tree_fails(self):
        self.put("scratch.txt", "x", commit=False)
        self.assertFails("clean-tree")

    def test_wrong_branch_fails(self):
        self.git("checkout", "-q", "-b", "other")
        self.assertFails("branch")

    def test_origin_not_solancelab_fails(self):
        self.git("remote", "set-url", "origin", "https://github.com/someone/demo.git")
        self.assertFails("origin")

    def test_origin_rewritten_by_insteadof_fails(self):
        self.git("config", "url.https://github.com/evil/.insteadOf", "https://github.com/SolanceLab/")
        self.assertFails("origin")

    def test_origin_push_url_rewritten_fails(self):
        self.git("config", "url.https://github.com/evil/.pushInsteadOf", "https://github.com/SolanceLab/")
        self.assertFails("origin")

    def test_origin_second_push_url_external_fails(self):
        self.git("remote", "set-url", "--push", "origin", "https://github.com/SolanceLab/demo.git")
        self.git("remote", "set-url", "--add", "--push", "origin", "https://github.com/someone/demo.git")
        self.assertFails("origin")

    def test_origin_ssh_form_passes(self):
        self.git("remote", "set-url", "origin", "git@github.com:SolanceLab/demo.git")
        self.assertPasses("origin")

    def test_tests_failing_fails(self):
        self.put("Makefile", "test:\n\t@false\n")
        self.assertFails("tests")

    def test_tests_detail_has_count(self):
        text = self.assertPasses("tests")
        self.assertIn("Ran 3 tests", self.line(text, "tests"))

    def test_no_test_command_fails(self):
        self.drop("Makefile")
        text = self.assertFails("tests")
        self.assertIn("no test command", self.line(text, "tests"))

    def test_release_check_failing_fails(self):
        write(self.rc_code, "1")
        text = self.assertFails("release-check")
        self.assertIn("layout broken", self.line(text, "release-check"))

    def test_signature_not_signed_fails(self):
        write(self.sig, "NOT signed")
        self.assertFails("signature")

    def test_licence_differs_fails(self):
        self.put("LICENSE.md", "different\n")
        self.assertFails("licence-notice")

    def test_notice_lacks_required_notice_fails(self):
        self.put("NOTICE.md", "# Notices\n\nnothing here\n")
        text = self.assertFails("licence-notice")
        self.assertIn("Required Notice", self.line(text, "licence-notice"))

    def test_all_rights_reserved_fails(self):
        self.put("src.py", "# All Rights Reserved\n")
        self.assertFails("no-house-header")

    def test_all_rights_reserved_ok_when_third_party(self):
        self.put("vendor/lib.js", "// All rights reserved by Them\n")
        self.put("NOTICE.md", NOTICE.replace("None.", "- `vendor/lib.js` MIT"))
        self.assertPasses("no-house-header")

    def test_house_header_fails_even_when_third_party(self):
        self.put("vendor/lib.js", "// Solance House \u2014 private\n")
        self.put("NOTICE.md", NOTICE.replace("None.", "- `vendor/lib.js` MIT"))
        self.assertFails("no-house-header")

    def test_binary_file_skipped(self):
        with open(os.path.join(self.repo, "blob.bin"), "wb") as f:
            f.write(b"\xff\xfe\x00all rights reserved")
        self.commit("bin")
        self.assertPasses("no-house-header")

    def test_coauthor_ahead_of_origin_fails(self):
        self.put("a.txt", "a")
        self.git("commit", "-q", "--allow-empty", "-m", "x\n\nCo-Authored-By: Claude Sonnet <noreply@anthropic.com>")
        self.assertFails("no-coauthor")

    def test_coauthor_already_at_origin_passes(self):
        self.git("commit", "-q", "--allow-empty", "-m", "x\n\nCo-authored-by: Claude <noreply@anthropic.com>")
        self.git("update-ref", "refs/remotes/origin/main", "HEAD")
        self.assertPasses("no-coauthor")

    def test_coauthor_without_origin_ref_checks_all(self):
        self.git("commit", "-q", "--allow-empty", "-m", "x\n\nco-authored-by: Claude")
        self.git("update-ref", "-d", "refs/remotes/origin/main")
        self.assertFails("no-coauthor")

    def test_human_coauthor_passes(self):
        self.git("commit", "-q", "--allow-empty", "-m", "x\n\nCo-authored-by: Marta <marta@example.com>")
        self.assertPasses("no-coauthor")

    def test_mixed_human_and_ai_coauthor_fails(self):
        self.git("commit", "-q", "--allow-empty", "-m",
                 "x\n\nCo-authored-by: Marta <marta@example.com>\nCo-Authored-By: GitHub Copilot <c@x.io>")
        text = self.assertFails("no-coauthor")
        self.assertIn("AI co-author trailer", self.line(text, "no-coauthor"))

    def test_history_messages_pass_and_fail(self):
        self.assertPasses("history-messages")
        self.git("commit", "-q", "--allow-empty", "-m", "add the design page")
        self.assertPasses("history-messages")
        self.git("commit", "-q", "--allow-empty", "-m", "re-sign the files")
        text = self.assertFails("history-messages")
        self.assertIn("message mentions", self.line(text, "history-messages"))

    def test_work_link_lines_fail_in_history(self):
        for msg in ("add why\n\nWork: commit-why", "tidy\n\nsession: 82402cef", "fix\n\nDecision: keep-it-plain"):
            self.git("commit", "-q", "--allow-empty", "-m", msg)
            text = self.assertFails("history-messages")
            self.assertIn("private work link", self.line(text, "history-messages"))
            self.git("reset", "-q", "--hard", "HEAD~1")
        self.git("commit", "-q", "--allow-empty", "-m", "the work: a plain sentence mid-line")
        self.assertPasses("history-messages")

    def test_committed_hash_line_is_real_content(self):
        self.git("commit", "-q", "--allow-empty", "-m", "tidy\n\n# signature pass")
        text = self.assertFails("history-messages")
        self.assertIn("message mentions", self.line(text, "history-messages"))

    def test_signed_off_by_without_email_is_not_skipped(self):
        self.git("commit", "-q", "--allow-empty", "-m", "tidy\n\nSigned-off-by: watermark bot")
        self.assertFails("history-messages")

    def test_signed_off_by_with_email_is_skipped(self):
        self.git("commit", "-q", "--allow-empty", "-m", "tidy\n\nSigned-off-by: Marta <m@example.com>")
        self.assertPasses("history-messages")

    def test_new_forbidden_words_fail_in_history(self):
        for w in ("unsigned files", "the solance mark", "watermarking"):
            self.git("commit", "-q", "--allow-empty", "-m", w)
            self.assertFails("history-messages")
            self.git("reset", "-q", "--hard", "HEAD~1")

    def test_ai_author_ahead_fails(self):
        self.git("commit", "-q", "--allow-empty", "--author=Grok Helper <g@example.com>", "-m", "x")
        text = self.assertFails("no-coauthor")
        self.assertIn("author or committer", self.line(text, "no-coauthor"))

    def test_ai_committer_email_ahead_fails(self):
        env = dict(os.environ, GIT_COMMITTER_EMAIL="bot@x.ai")
        subprocess.run(["git", "-C", self.repo, "commit", "-q", "--allow-empty", "-m", "x"],
                       check=True, capture_output=True, env=env)
        self.assertFails("no-coauthor")

    def test_noreply_anthropic_author_fails(self):
        self.git("commit", "-q", "--allow-empty", "--author=Someone <noreply@anthropic.com>", "-m", "x")
        self.assertFails("no-coauthor")

    def test_human_with_ai_substring_passes(self):
        self.git("commit", "-q", "--allow-empty", "--author=Glmore Hermesson <alex.aimee@example.com>",
                 "-m", "x\n\nCo-authored-by: Max Aiden <max.aiden@example.com>")
        self.assertPasses("no-coauthor")

    def test_ai_name_list_trailers_fail(self):
        for n in ("Qwen", "GLM-5", "Hermes Agent", "DeepSeek", "Llama", "Mistral", "Perplexity", "xAI"):
            self.git("commit", "-q", "--allow-empty", "-m", "x\n\nCo-authored-by: %s <b@example.com>" % n)
            self.assertFails("no-coauthor")
            self.git("reset", "-q", "--hard", "HEAD~1")

    def test_origin_name_dotdot_fails(self):
        self.git("remote", "set-url", "origin", "https://github.com/SolanceLab/..")
        self.assertFails("origin")

    def test_origin_name_with_odd_characters_fails(self):
        self.git("remote", "set-url", "origin", "https://github.com/SolanceLab/de%6Do")
        self.assertFails("origin")

    def test_clean_tree_after_tests(self):
        self.assertPasses("clean-tree-after-tests")
        self.put("Makefile", "test:\n\t@echo dirty >> README.md; echo 'Ran 1 tests'; echo OK\n")
        text = self.assertFails("clean-tree-after-tests")
        self.assertStatus(text, "tests", "PASS")
        self.assertStatus(text, "clean-tree", "PASS")
        self.assertIn("left changes behind", self.line(text, "clean-tree-after-tests"))

    def test_house_header_variants_fail(self):
        for variant in ("Solance House - private", "Solance House \u2013 private", "Solance House\u2014private",
                        "Solance House: internal", "Solance House   -x", "# SOLANCE HOUSE \u2014 x"):
            self.put("src.py", "x = 1\n\"\"\"doc %s\"\"\"\n" % variant)
            self.assertFails("no-house-header")
        self.put("src.py", "x = 1  # the Solance House is a place\n")
        self.assertPasses("no-house-header")

    def test_house_header_pattern_files_are_skipped_by_exact_path(self):
        self.put("plugin/skills/ship-rail/release_check.py", "X = 'Solance House \u2014 x'\n")
        self.assertPasses("no-house-header")
        self.put("plugin/skills/ship-rail/other.py", "X = 'Solance House \u2014 x'\n")
        self.assertFails("no-house-header")

    def test_house_header_in_non_utf8_file_found(self):
        with open(os.path.join(self.repo, "latin.txt"), "wb") as f:
            f.write(b"caf\xe9\nSolance House \xe2\x80\x94 x\n")
        self.commit("latin")
        text = self.assertFails("no-house-header")
        self.assertIn("latin.txt:2", self.line(text, "no-house-header"))

    def test_third_party_dot_slash_path_exempt(self):
        self.put("vendor/lib.js", "// All rights reserved by Them\n")
        self.put("NOTICE.md", NOTICE.replace("None.", "- `./vendor/lib.js` MIT"))
        self.assertPasses("no-house-header")

    def test_history_messages_already_at_origin_passes(self):
        self.git("commit", "-q", "--allow-empty", "-m", "add a signature")
        self.git("update-ref", "refs/remotes/origin/main", "HEAD")
        self.assertPasses("history-messages")


FAKE_VERIFY = r'''
import fnmatch, os, subprocess, sys
d = sys.argv[2]
out = subprocess.run(["git", "-C", d, "ls-files"], capture_output=True, text=True).stdout
skip = os.path.join(d, ".git", "info", "solance-mark")
pats = open(skip).read().split() if os.path.isfile(skip) else []
bad = [f for f in out.split("\n") if f.endswith(".py") and not any(fnmatch.fnmatch(f, p) for p in pats)
       and "# NOTICE" not in open(os.path.join(d, f)).read().split("\n")[:2]]
if bad:
    print("NOT signed: %s" % bad); sys.exit(1)
print("signature intact")
'''


def sc_markers():
    import ship_rail_sigcheck
    return ship_rail_sigcheck.notice_markers("NOTICE")


class TestHistorySigned(GateCase):
    def setUp(self):
        super().setUp()
        tool = os.path.join(self.root, "verify-tool.py")
        write(tool, FAKE_VERIFY)
        p = mock.patch.dict(os.environ, {"SHIP_RAIL_SOLANCE_MARK": tool})
        p.start()
        self.addCleanup(p.stop)
        # sign the fixture's one .py file, then treat that as already pushed
        self.put("tests/test_x.py", "# NOTICE\nx = 1\n")
        self.git("update-ref", "refs/remotes/origin/main", "HEAD")

    def head_short(self):
        return subprocess.run(["git", "-C", self.repo, "rev-parse", "--short=7", "HEAD"], check=True,
                              capture_output=True, text=True).stdout.strip()

    def test_none_ahead_passes(self):
        text = self.assertPasses("history-signed")
        self.assertIn("none ahead", self.line(text, "history-signed"))

    def test_none_ahead_signature_only_head_fails(self):
        write(os.path.join(self.repo, ".git", "info", "solance-mark-notice"), "NOTICE\n")
        self.put("a.py", "# NOTICE\nb = 2\na = 1\n")
        self.git("update-ref", "refs/remotes/origin/main", "HEAD")
        self.put("a.py", "# NOTICE\na = 1\nb = 2\n")  # reorder only
        self.git("update-ref", "refs/remotes/origin/main", "HEAD")  # nothing ahead now
        sha = self.head_short()
        text = self.assertFails("history-signed")
        self.assertIn("HEAD %s is signature-only" % sha, self.line(text, "history-signed"))

    def test_none_ahead_real_change_head_passes(self):
        self.put("a.py", "# NOTICE\na = 1\n")
        self.git("update-ref", "refs/remotes/origin/main", "HEAD")
        self.assertPasses("history-signed")

    def test_none_ahead_root_commit_passes(self):
        root = subprocess.run(["git", "-C", self.repo, "rev-list", "--max-parents=0", "HEAD"], check=True,
                              capture_output=True, text=True).stdout.split()[0]
        self.git("update-ref", "refs/remotes/origin/main", root)
        self.git("reset", "-q", "--hard", root)
        self.assertPasses("history-signed")

    def test_signed_history_passes(self):
        self.put("a.py", "# NOTICE\na = 1\n")
        self.put("b.py", "# NOTICE\nb = 1\n")
        text = self.assertPasses("history-signed")
        self.assertIn("2 commit(s)", self.line(text, "history-signed"))

    def test_unsigned_middle_commit_fails_naming_it(self):
        self.put("a.py", "# NOTICE\na = 1\n")
        self.put("b.py", "b = 1\n")
        bad = self.head_short()
        self.put("b.py", "# NOTICE\nb = 1\n")  # fixed later: the history still holds the bad commit
        text = self.assertFails("history-signed")
        self.assertIn(bad, self.line(text, "history-signed"))
        self.assertIn("unsigned content", self.line(text, "history-signed"))

    def test_signature_only_commit_fails_naming_it(self):
        write(os.path.join(self.repo, ".git", "info", "solance-mark-notice"), "NOTICE\n")
        self.put("a.py", "# NOTICE\nb = 2\na = 1\n")
        self.git("update-ref", "refs/remotes/origin/main", "HEAD")
        self.put("a.py", "# NOTICE\na = 1\nb = 2\n")  # only the line order moved
        bad = self.head_short()
        text = self.assertFails("history-signed")
        self.assertIn(bad, self.line(text, "history-signed"))
        self.assertIn("signature-only commit", self.line(text, "history-signed"))

    def test_export_ignore_unsigned_file_in_middle_commit_fails(self):
        # git archive would drop an export-ignore file; the temporary-index export keeps it
        self.put(".gitattributes", "foo.py export-ignore\n")
        self.put("foo.py", "f = 1\n")
        bad = self.head_short()
        self.drop("foo.py")
        text = self.assertFails("history-signed")
        self.assertIn(bad, self.line(text, "history-signed"))
        self.assertIn("unsigned content", self.line(text, "history-signed"))

    def test_notice_under_shebang_only_is_signature_only(self):
        write(os.path.join(self.repo, ".git", "info", "solance-mark-notice"), "NOTICE\n")
        self.put("s.py", "#!/usr/bin/env python3\nx = 1\n")
        self.git("update-ref", "refs/remotes/origin/main", "HEAD")
        self.put("s.py", "#!/usr/bin/env python3\n# NOTICE\nx = 1\n")
        bad = self.head_short()
        text = self.assertFails("history-signed")
        self.assertIn(bad, self.line(text, "history-signed"))
        self.assertIn("signature-only commit", self.line(text, "history-signed"))

    def test_js_brace_reorder_plus_notice_is_signature_only(self):
        write(os.path.join(self.repo, ".git", "info", "solance-mark-notice"), "NOTICE\n")
        self.put("app.ts", "import { b, a } from './x'\nrun()\n")
        self.git("update-ref", "refs/remotes/origin/main", "HEAD")
        self.put("app.ts", "// NOTICE\nimport { a, b } from './x'\nrun()\n")
        text = self.assertFails("history-signed")
        self.assertIn("signature-only commit", self.line(text, "history-signed"))
        self.git("update-ref", "refs/remotes/origin/main", "HEAD")
        self.put("app.ts", "// NOTICE\nimport { b, a } from './x'\nrun()\nmore()\n")
        self.assertPasses("history-signed")  # a brace reorder plus a real new line is real work

    def test_rename_plus_notice_only_is_signature_only(self):
        write(os.path.join(self.repo, ".git", "info", "solance-mark-notice"), "NOTICE\n")
        body = "".join("v%d = %d\n" % (i, i) for i in range(8))
        self.put("a.py", body)
        self.git("update-ref", "refs/remotes/origin/main", "HEAD")
        self.git("mv", "a.py", "b.py")
        write(os.path.join(self.repo, "b.py"), "# NOTICE\n" + body)
        self.commit("move")
        text = self.assertFails("history-signed")
        self.assertIn("signature-only commit (b.py)", self.line(text, "history-signed"))

    # -- the owner's one-time notice-line exception
    OLD_N = ("// Solance House \u2014 Copyright (c) 2026 House of Solance. All rights reserved. Required Notice: "
             "Copyright (c) 2026 House of Solance (https://github.com/SolanceLab)")
    NEW_N = ("// Demo \u2014 Copyright (c) 2026 House of Solance. PolyForm Noncommercial 1.0.0. Required Notice: "
             "Copyright (c) 2026 House of Solance (https://github.com/SolanceLab)")

    def swap_commit(self, old_body, new_body, new_notice=None, prefix=""):
        write(os.path.join(self.repo, ".git", "info", "solance-mark-notice"), "NOTICE\n")
        self.put("a.js", prefix + self.OLD_N + "\n" + old_body)
        self.git("update-ref", "refs/remotes/origin/main", "HEAD")
        self.put("a.js", prefix + (new_notice or self.NEW_N) + "\n" + new_body)
        return subprocess.run(["git", "-C", self.repo, "rev-parse", "HEAD"], check=True,
                              capture_output=True, text=True).stdout.strip()

    def allow(self, repo, commit):
        path = os.path.join(self.root, "notice-exceptions.json")
        write(path, json.dumps([{"repo": repo, "commit": commit}]))
        p = mock.patch.object(publish_gate, "_exceptions_path", lambda: path)
        p.start()
        self.addCleanup(p.stop)

    def test_notice_swap_without_exception_fails(self):
        self.swap_commit("x = 1\n", "x = 1\n")
        self.assertFails("history-signed")

    def test_notice_swap_with_exception_passes(self):
        sha = self.swap_commit("x = 1\n", "x = 1\n")
        self.allow("demo", sha)
        self.assertPasses("history-signed")

    def test_notice_swap_under_shebang_with_exception_passes(self):
        sha = self.swap_commit("x = 1\n", "x = 1\n", prefix="#!/usr/bin/env node\n")
        self.allow("demo", sha)
        self.assertPasses("history-signed")

    def test_exception_for_another_repo_does_not_apply(self):
        sha = self.swap_commit("x = 1\n", "x = 1\n")
        self.allow("other", sha)
        self.assertFails("history-signed")

    def test_exception_for_another_commit_does_not_apply(self):
        self.swap_commit("x = 1\n", "x = 1\n")
        self.allow("demo", "0" * 40)
        self.assertFails("history-signed")

    def test_exception_does_not_cover_moved_lines(self):
        sha = self.swap_commit("b = 2\na = 1\n", "a = 1\nb = 2\n")
        self.allow("demo", sha)
        text = self.assertFails("history-signed")
        self.assertIn("signature-only commit (a.js)", self.line(text, "history-signed"))

    def test_exception_needs_the_standard_notice_line(self):
        odd = self.NEW_N.replace("PolyForm Noncommercial 1.0.0. ", "")
        sha = self.swap_commit("x = 1\n", "x = 1\n", new_notice=odd)
        self.allow("demo", sha)
        self.assertFails("history-signed")

    def test_exception_file_unreadable_means_no_exception(self):
        sha = self.swap_commit("x = 1\n", "x = 1\n")
        path = os.path.join(self.root, "bad.json")
        write(path, "not json")
        p = mock.patch.object(publish_gate, "_exceptions_path", lambda: path)
        p.start()
        self.addCleanup(p.stop)
        self.assertFails("history-signed")

    def test_environment_cannot_redirect_the_exception_list(self):
        sha = self.swap_commit("x = 1\n", "x = 1\n")
        path = os.path.join(self.root, "elsewhere.json")
        write(path, json.dumps([{"repo": "demo", "commit": sha}]))
        with mock.patch.dict(os.environ, {"SHIP_RAIL_NOTICE_EXCEPTIONS": path}):
            self.assertFails("history-signed")

    def test_exception_does_not_cover_a_rename(self):
        write(os.path.join(self.repo, ".git", "info", "solance-mark-notice"), "NOTICE\n")
        body = "".join("v%d = %d\n" % (i, i) for i in range(60))
        self.put("a.js", self.OLD_N + "\n" + body)
        self.git("update-ref", "refs/remotes/origin/main", "HEAD")
        self.git("mv", "a.js", "b.js")
        write(os.path.join(self.repo, "b.js"), self.NEW_N + "\n" + body)
        self.commit("move")
        sha = subprocess.run(["git", "-C", self.repo, "rev-parse", "HEAD"], check=True,
                             capture_output=True, text=True).stdout.strip()
        self.allow("demo", sha)
        self.assertFails("history-signed")

    def test_exception_does_not_cover_a_mode_change(self):
        write(os.path.join(self.repo, ".git", "info", "solance-mark-notice"), "NOTICE\n")
        self.put("a.js", self.OLD_N + "\nx = 1\n")
        self.git("update-ref", "refs/remotes/origin/main", "HEAD")
        write(os.path.join(self.repo, "a.js"), self.NEW_N + "\nx = 1\n")
        os.chmod(os.path.join(self.repo, "a.js"), 0o755)
        self.commit("chmod")
        sha = subprocess.run(["git", "-C", self.repo, "rev-parse", "HEAD"], check=True,
                             capture_output=True, text=True).stdout.strip()
        self.allow("demo", sha)
        self.assertFails("history-signed")

    def test_exception_does_not_cover_an_end_of_file_newline_change(self):
        sha = self.swap_commit("x = 1\n", "x = 1")
        self.allow("demo", sha)
        self.assertFails("history-signed")

    def test_exception_covers_the_same_block_comment_closer(self):
        for opener, closer, name in (("<!-- ", " -->", "a.html"), ("/* ", " */", "a.css")):
            old = opener + self.OLD_N[3:] + closer
            new = opener + self.NEW_N[3:] + closer
            self.assertTrue(publish_gate._only_standard_notice_swap(old + "\nx\n", new + "\nx\n"), name)

    def test_exception_rejects_a_different_or_missing_closer(self):
        old = "<!-- " + self.OLD_N[3:] + " -->"
        self.assertFalse(publish_gate._only_standard_notice_swap(old + "\nx\n", "<!-- " + self.NEW_N[3:] + " */\nx\n"))
        self.assertFalse(publish_gate._only_standard_notice_swap(old + "\nx\n", "<!-- " + self.NEW_N[3:] + "\nx\n"))
        self.assertFalse(publish_gate._only_standard_notice_swap(old + "\nx\n", "<!-- " + self.NEW_N[3:] + " --> trailing\nx\n"))

    def test_root_commit_is_not_compared(self):
        ctx = publish_gate.Ctx(self.repo, None, False)
        root = subprocess.run(["git", "-C", self.repo, "rev-list", "--max-parents=0", "HEAD"], check=True,
                              capture_output=True, text=True).stdout.split()[0]
        self.assertEqual(publish_gate._signature_only_file(ctx, root, set(), sc_markers()), (None, None))

    def test_diff_tree_failure_is_a_fail_naming_the_commit(self):
        self.put("a.py", "# NOTICE\na = 1\n")
        real = publish_gate.git

        def flaky(ctx, *args):
            if args and args[0] == "diff-tree":
                return 128, "", "fatal: bad object"
            return real(ctx, *args)
        with mock.patch.object(publish_gate, "git", flaky):
            text = self.assertFails("history-signed")
        self.assertIn(self.head_short(), self.line(text, "history-signed"))
        self.assertIn("cannot compare", self.line(text, "history-signed"))

    def test_real_change_commit_passes_signature_only_test(self):
        self.put("a.py", "# NOTICE\na = 1\n")
        self.git("update-ref", "refs/remotes/origin/main", "HEAD")
        self.put("a.py", "# NOTICE\na = 1\nb = 2\n")
        self.assertPasses("history-signed")

    def test_skip_list_is_honoured(self):
        write(os.path.join(self.repo, ".git", "info", "solance-mark"), "vendor_lib.py\n")
        self.put("vendor_lib.py", "v = 1\n")
        self.assertPasses("history-signed")

    def test_missing_tool_fails(self):
        with mock.patch.dict(os.environ, {"SHIP_RAIL_SOLANCE_MARK": "/nonexistent/m.py"}):
            code, text = self.gate()
        self.assertStatus(text, "history-signed", "FAIL")

    def test_too_many_ahead_fails(self):
        for i in range(publish_gate.HISTORY_CAP + 1):
            self.git("commit", "-q", "--allow-empty", "-m", "e%d" % i)
        text = self.assertFails("history-signed")
        self.assertIn("too many", self.line(text, "history-signed"))

    def test_without_origin_ref_checks_all_of_head(self):
        self.git("update-ref", "-d", "refs/remotes/origin/main")
        # with no origin ref the whole of HEAD is checked, so the fixture's unsigned first commit shows
        text = self.assertFails("history-signed")
        self.assertIn("unsigned content", self.line(text, "history-signed"))


class TestGhChecks(GateCase):
    def test_dependabot_critical_fails(self):
        self.mockfile("alerts.json", json.dumps([{"number": 1, "security_advisory": {"severity": "critical"}}]))
        self.assertFails("dependabot-alerts")

    def test_dependabot_high_via_vulnerability_fails(self):
        self.mockfile("alerts.json", json.dumps([{"number": 1, "security_vulnerability": {"severity": "high"}}]))
        self.assertFails("dependabot-alerts")

    def test_dependabot_medium_passes(self):
        self.mockfile("alerts.json", json.dumps([{"number": 1, "security_advisory": {"severity": "medium"}}]))
        self.assertPasses("dependabot-alerts")

    def test_dependabot_empty_array_passes(self):
        self.assertPasses("dependabot-alerts")

    def test_dependabot_gh_failure_fails(self):
        self.mockfile("alerts_fail", "1")
        text = self.assertFails("dependabot-alerts")
        self.assertIn("403", self.line(text, "dependabot-alerts"))

    def test_dependabot_empty_reply_fails(self):
        self.mockfile("alerts.json", "")
        text = self.assertFails("dependabot-alerts")
        self.assertIn("empty reply", self.line(text, "dependabot-alerts"))

    def test_dependabot_paginated_arrays_parsed(self):
        self.mockfile("alerts.json", '[{"number":1,"security_advisory":{"severity":"low"}}]\n'
                      '[{"number":2,"security_advisory":{"severity":"critical"}}]')
        text = self.assertFails("dependabot-alerts")
        self.assertIn("1 open critical/high alert(s) of 2", self.line(text, "dependabot-alerts"))

    def test_ci_failure_fails(self):
        self.mockfile("runs.json", json.dumps([{"name": "t", "conclusion": "failure", "headSha": self.tip}]))
        self.assertFails("ci-green")

    def test_ci_in_progress_fails(self):
        self.mockfile("runs.json", json.dumps([{"name": "t", "conclusion": "", "status": "in_progress",
                                                 "headSha": self.tip}]))
        self.assertFails("ci-green")

    def test_ci_no_runs_fails(self):
        self.mockfile("runs.json", "[]")
        self.assertFails("ci-green")

    def test_ci_old_green_run_fails(self):
        self.mockfile("runs.json", json.dumps([{"name": "t", "conclusion": "success", "headSha": SHA2}]))
        text = self.assertFails("ci-green")
        self.assertIn("bbbbbbb", self.line(text, "ci-green"))
        self.assertIn(self.tip[:7], self.line(text, "ci-green"))

    def test_ci_all_runs_on_tip_must_be_green(self):
        ok = {"name": "test", "conclusion": "success", "status": "completed", "headSha": self.tip}
        bad = {"name": "lint", "conclusion": "failure", "status": "completed", "headSha": self.tip}
        self.mockfile("runs.json", json.dumps([ok, bad]))
        text = self.assertFails("ci-green")
        self.assertIn("lint failure", self.line(text, "ci-green"))
        self.mockfile("runs.json", json.dumps([ok, dict(ok, name="lint")]))
        self.assertPasses("ci-green")
        slow = {"name": "slow", "conclusion": "", "status": "in_progress", "headSha": self.tip}
        self.mockfile("runs.json", json.dumps([ok, slow]))
        self.assertFails("ci-green")

    def test_ci_ignores_dependabot_update_runs(self):
        # Dependabot's own "Update" jobs (event "dynamic") are not the repo's CI.
        # Real failure seen 7 Nov on vault-map/antechamber/scriptorium: test + secret-scan
        # green on the tip, only "npm_and_yarn in /. - Update" failed, and the gate read FAIL.
        ok = {"name": "test", "conclusion": "success", "status": "completed",
              "headSha": self.tip, "event": "push"}
        bot = {"name": "npm_and_yarn in /. - Update #1", "conclusion": "failure",
               "status": "completed", "headSha": self.tip, "event": "dynamic"}
        self.mockfile("runs.json", json.dumps([bot, ok]))
        self.assertPasses("ci-green")
        # Only Dependabot runs on the tip: no real CI ran, so it still fails.
        self.mockfile("runs.json", json.dumps([dict(bot, conclusion="success")]))
        self.assertFails("ci-green")

    def test_ci_ignores_runs_of_other_commits(self):
        ok = {"name": "test", "conclusion": "success", "status": "completed", "headSha": self.tip}
        old_bad = {"name": "test", "conclusion": "failure", "status": "completed", "headSha": SHA2}
        self.mockfile("runs.json", json.dumps([old_bad, ok]))
        self.assertPasses("ci-green")

    def test_ci_requests_twenty_runs(self):
        log = os.path.join(self.root, "gh.log")
        gh = os.path.join(self.mock, "gh")
        write(gh, MOCK_GH.replace('args="$*"', 'args="$*"\necho "$args" >> %s' % log))
        os.chmod(gh, 0o755)
        self.gate()
        with open(log) as f:
            self.assertIn("--limit 20", f.read())

    def test_dependabot_entry_without_number_fails(self):
        self.mockfile("alerts.json", json.dumps([{"security_advisory": {"severity": "low"}}]))
        text = self.assertFails("dependabot-alerts")
        self.assertIn("unexpected reply shape", self.line(text, "dependabot-alerts"))

    def test_ci_ls_remote_failure_fails(self):
        shutil.rmtree(self.bare)
        self.assertFails("ci-green")

    def test_ci_green_notes_commits_ahead(self):
        self.put("extra.txt", "x\n")
        code, text = self.gate()
        self.assertStatus(text, "ci-green", "PASS")
        self.assertIn("1 commits ahead; CI cannot have run on them yet", self.line(text, "ci-green"))

    def test_garbage_gh_is_fail_not_traceback_and_later_checks_run(self):
        self.mockfile("gh_garbage", "1")
        code, text = self.gate()
        self.assertEqual(code, 1)
        self.assertStatus(text, "dependabot-alerts", "FAIL")
        self.assertStatus(text, "ci-green", "FAIL")
        self.assertIn("ci-exists:", text)
        self.assertIn("parity:codex-connection:", text)
        self.assertNotIn("Traceback", text)

    def test_missing_gh_binary_fails(self):
        with mock.patch.dict(os.environ, {"SHIP_RAIL_GH": os.path.join(self.root, "nope")}):
            code, text = self.gate()
        self.assertStatus(text, "dependabot-alerts", "FAIL")
        self.assertStatus(text, "ci-green", "FAIL")

    def test_missing_tools_never_pass(self):
        with mock.patch.dict(os.environ, {"SHIP_RAIL_RELEASE_CHECK": "/nonexistent/rc.py",
                                          "SHIP_RAIL_SOLANCE_MARK": "/nonexistent/m.py"}):
            code, text = self.gate()
        self.assertStatus(text, "release-check", "FAIL")
        self.assertStatus(text, "signature", "FAIL")

    def test_crashing_check_becomes_fail_and_rest_run(self):
        def boom(ctx):
            raise RuntimeError("kaboom")
        with mock.patch.object(publish_gate, "check_branch", boom):
            code, text = self.gate()
        self.assertEqual(code, 1)
        self.assertIn("FAIL  branch: crashed: kaboom", text)
        self.assertIn("PASS  clean-tree:", text)
        self.assertIn("ci-secret-scan:", text)


class TestCiAndLayout(GateCase):
    def test_no_workflows_fails(self):
        self.drop(".github/workflows")
        self.assertFails("ci-exists")
        self.assertFails("ci-secret-scan")

    def test_workflow_without_tests_fails(self):
        self.put(".github/workflows/test.yml", "on:\n  push:\njobs: {}\n# gitleaks\n")
        text = self.assertFails("ci-exists")
        self.assertIn("no test command", self.line(text, "ci-exists"))

    def _push_form(self, on_block, expect):
        self.put(".github/workflows/test.yml",
                 on_block + "jobs:\n  t:\n    steps:\n      - run: make test\n")
        (self.assertPasses if expect else self.assertFails)("ci-exists")

    def test_push_trigger_scalar_passes(self):
        self._push_form("on: push\n", True)

    def test_push_trigger_list_passes(self):
        self._push_form("on: [push, pull_request]\n", True)

    def test_push_trigger_block_list_passes(self):
        self._push_form("on:\n  - pull_request\n  - push\n", True)

    def test_push_trigger_mapping_passes(self):
        self._push_form("on:\n  pull_request:\n  push:\n    branches: [main]\n", True)

    def test_pr_only_workflow_mentioning_push_fails(self):
        self._push_form("on:\n  pull_request:\n    branches: [push-fix]\n", False)
        self.put(".github/workflows/test.yml",
                 "on: pull_request\njobs:\n  t:\n    steps:\n      - run: make test # push later\n")
        self.assertFails("ci-exists")

    def test_no_gitleaks_fails(self):
        self.put(".github/workflows/test.yml", WORKFLOW.replace("gitleaks", "other"))
        self.assertPasses("ci-exists")
        self.assertFails("ci-secret-scan")

    def test_commented_test_command_does_not_count(self):
        self.put(".github/workflows/test.yml",
                 "on: push\njobs:\n  t:\n    steps:\n      # - run: make test\n      - run: echo hi\n")
        text = self.assertFails("ci-exists")
        self.assertIn("no test command", self.line(text, "ci-exists"))

    def test_commented_gitleaks_does_not_count(self):
        self.put(".github/workflows/test.yml", WORKFLOW.replace("      - uses: gitleaks/gitleaks-action@v2\n",
                                                                 "    # - uses: gitleaks/gitleaks-action@v2\n"))
        self.assertPasses("ci-exists")
        self.assertFails("ci-secret-scan")

    def _untrack(self, *paths):
        self.put(".gitignore", "\n".join(paths) + "\n")
        self.git("rm", "-r", "-q", "--cached", *paths)
        self.commit("untrack")

    def test_gitignored_tests_dir_fails_template(self):
        self._untrack("tests/")
        text = self.assertFails("template:tests/")
        self.assertIn("present but not tracked", self.line(text, "template:tests/"))

    def test_gitignored_mcp_json_fails_parity(self):
        self._untrack("plugin/.mcp.json")
        text = self.assertFails("parity:codex-connection")
        self.assertIn("not tracked", self.line(text, "parity:codex-connection"))

    def test_gitignored_manifest_fails_parity(self):
        self._untrack("plugin/.codex-plugin/plugin.json")
        text = self.assertFails("parity:codex-manifest")
        self.assertIn("not tracked", self.line(text, "parity:codex-manifest"))

    def test_no_dependabot_yml_fails(self):
        self.drop(".github/dependabot.yml")
        self.assertFails("dependabot-config")

    def test_missing_contract_names_itself(self):
        self.drop("CONTRACT.md")
        self.assertFails("template:CONTRACT.md")

    def test_missing_readme_section_fails(self):
        self.put("README.md", "# ROOM\n\n## What it is\n")
        self.assertFails("template:README-section:Licence")
        self.assertPasses("template:README-section:What it is")

    def test_template_dir_missing_is_single_fail(self):
        with mock.patch.dict(os.environ, {"SHIP_RAIL_TEMPLATE": os.path.join(self.root, "none")}):
            code, text = self.gate()
        self.assertStatus(text, "template", "FAIL")
        self.assertStatus(text, "licence-notice", "FAIL")

    def test_kind_tool_without_plugin_passes(self):
        self.put("release.json", json.dumps({"kind": "tool"}))
        self.drop("plugin")
        code, text = self.gate()
        self.assertStatus(text, "parity", "PASS")
        self.assertStatus(text, "template:plugin/", "PASS")
        self.assertEqual(code, 0, text)

    def test_mcp_room_without_plugin_fails(self):
        self.drop("plugin")
        self.assertFails("template:plugin/")
        self.assertFails("parity")

    def test_missing_codex_manifest_fails(self):
        self.drop("plugin/.codex-plugin")
        self.assertFails("parity:codex-manifest")

    def test_codex_connection_file_missing_fails(self):
        self.drop("plugin/.mcp.json")
        self.assertFails("parity:codex-connection")

    def test_codex_connection_symlink_fails(self):
        outside = os.path.join(self.root, "outside.json")
        write(outside, "{}")
        os.remove(os.path.join(self.repo, "plugin", ".mcp.json"))
        os.symlink(outside, os.path.join(self.repo, "plugin", ".mcp.json"))
        self.commit("symlink")
        self.assertFails("parity:codex-connection")

    def test_codex_connection_escaping_plugin_fails(self):
        self.put("plugin/.codex-plugin/plugin.json", json.dumps({"mcpServers": "../release.json"}))
        self.assertFails("parity:codex-connection")

    def test_skill_room_needs_no_connection(self):
        self.put("release.json", json.dumps({"kind": "skill-room"}))
        self.put("plugin/.codex-plugin/plugin.json", json.dumps({"name": "x"}))
        self.assertPasses("parity:codex-connection")


class TestTagChecks(GateCase):
    def test_changelog_mismatch_fails(self):
        self.put("CHANGELOG.md", "## 0.9.0\n")
        self.assertFails("changelog-version", tag="v1.0.0")

    def test_bad_tag_format_fails(self):
        self.assertFails("changelog-version", tag="1.0")

    def test_publish_yes_present_passes(self):
        self.assertPasses("publish-yes", tag="v1.0.0")

    def test_publish_yes_absent_fails(self):
        write(self.devlog, "- nothing\n")
        self.assertFails("publish-yes", tag="v1.0.0")

    def test_publish_yes_different_tag_fails(self):
        write(self.devlog, yes_line(tag="v1.0.1"))
        self.assertFails("publish-yes", tag="v1.0.0")

    def test_publish_yes_longer_tag_prefix_fails(self):
        write(self.devlog, yes_line(tag="v1.0.01"))
        self.assertFails("publish-yes", tag="v1.0.0")

    def _yes(self, text, name="demo", tag="v1.0.0"):
        write(self.devlog, text)
        ctx = types.SimpleNamespace(name=name, owner="SolanceLab", tag=tag, decisions=None, repo=self.repo)
        return publish_gate.check_publish_yes(ctx)[0]

    def test_publish_yes_shaped_line_passes(self):
        self.assertTrue(self._yes(yes_line()))

    def test_publish_yes_checkpoint_mention_fails(self):
        self.assertFalse(self._yes("- 2026-11-15 · session: x · project: demo · publish-yes demo v1.0.0 done · proof: commit abc1234\n"
                                   "- publish-yes demo v1.0.0, Alex Example: go.\n"))

    def test_publish_yes_other_name_fails(self):
        self.assertFalse(self._yes(yes_line().replace('yes: Alex Example (', 'yes: Sam (')))

    def test_publish_yes_tag_prefix_fails(self):
        self.assertFalse(self._yes(yes_line(tag="v1.0.0.1")))

    def test_publish_yes_repo_prefix_fails(self):
        self.assertFalse(self._yes(yes_line(), name="demo-x"))

    def test_publish_yes_split_line_fails(self):
        self.assertFalse(self._yes('- 2026-11-15 · session: abc\n123 · project: demo · publish-yes demo v1.0.0 · yes: Alex Example (17:22 "ok")\n'
                                   '- 2026-11-15 · session: a · project: w\nx · publish-yes demo v1.0.0 · yes: Alex Example\n'))

    def test_publish_yes_incomplete_lines_fail(self):
        head = '- 2026-11-15 · session: a · project: demo · publish-yes demo v1.0.0 · yes: '
        for tail in ('', 'Alex Example', 'Alex Example (25:00 "ok")', 'Alex Example (17:22 "")'):
            self.assertFalse(self._yes(head + tail + "\n"), tail)
        self.assertTrue(self._yes(head + 'Alex Example (17:22 "go")\n'))
        self.assertTrue(self._yes(head + 'Alex Example (17:22 "go") · a note\n'))

    def test_publish_yes_missing_file_fails(self):
        os.remove(self.devlog)
        self.assertFails("publish-yes", tag="v1.0.0")

    # -- where the yes is read from (yes_record.py): the released repo's own DEVLOG
    def test_publish_yes_only_in_another_devlog_fails(self):
        write(self.devlog, "- nothing\n")
        write(os.path.join(self.root, "DEVLOG.md"), yes_line())     # a Workspace-style shared log: not read
        self.assertFails("publish-yes", tag="v1.0.0")

    def test_publish_yes_reads_the_indexed_log_inside_the_repo(self):
        mapped = os.path.join(self.repo, "docs", "LOG.md")
        write(mapped, yes_line())
        with open(os.path.join(self.repo, ".git", "info", "exclude"), "a") as fh:
            fh.write("docs/LOG.md\n")                                # a mapped yes file must be ignored by git
        write(self.index, json.dumps({"ships": [mapped]}))
        write(self.devlog, "- nothing\n")
        self.assertPasses("publish-yes", tag="v1.0.0")
        write(mapped, "- nothing\n")
        text = self.assertFails("publish-yes", tag="v1.0.0")
        self.assertIn("--file " + os.path.realpath(mapped), text)     # the writer gets the canonical path

    def test_publish_yes_two_indexed_logs_in_one_repo_refuse(self):
        a, b = (os.path.join(self.repo, n) for n in ("A.md", "B.md"))
        write(a, yes_line())
        write(b, yes_line())
        write(self.index, json.dumps({"ships": [a, b]}))
        self.assertFails("publish-yes", tag="v1.0.0")

    def test_publish_yes_invalid_index_refuses(self):
        write(self.index, "{not json")
        self.assertFails("publish-yes", tag="v1.0.0")

    def test_publish_yes_unreadable_mapped_log_refuses(self):
        mapped = os.path.join(self.repo, "LOG.md")
        write(self.index, json.dumps({"ships": [mapped]}))          # inside the repo, file absent
        self.assertFails("publish-yes", tag="v1.0.0")

    def test_publish_yes_target_mismatch_refuses(self):
        for name, owner in (("other", "SolanceLab"), ("demo", "OtherOwner")):    # other repo, or same name under another owner
            ctx = types.SimpleNamespace(name=name, owner=owner, tag="v1.0.0", decisions=None, repo=self.repo)
            ok, detail = publish_gate.check_publish_yes(ctx)
            self.assertFalse(ok)
            self.assertIn("target mismatch", detail)

    def test_publish_yes_tracked_devlog_refuses_and_prints_no_writer_command(self):
        write(self.devlog, yes_line())
        subprocess.run(["git", "-C", self.repo, "add", "-f", "DEVLOG.md"], check=True)
        text = self.assertFails("publish-yes", tag="v1.0.0")
        self.assertIn("tracked", text)
        self.assertNotIn("ships.py yes", text)

    def test_publish_yes_failure_prints_the_command_for_the_resolved_file(self):
        write(self.devlog, "- nothing\n")
        text = self.assertFails("publish-yes", tag="v1.0.0")
        self.assertIn("ships.py yes --project demo --tag v1.0.0", text)
        self.assertIn("--file " + os.path.realpath(self.devlog), text)

    def test_publish_yes_test_override_names_the_one_file(self):
        other = os.path.join(self.root, "other.md")
        write(other, yes_line())
        write(self.devlog, "- nothing\n")
        with mock.patch.dict(os.environ, {"SHIP_RAIL_DECISIONS": other}):
            self.assertPasses("publish-yes", tag="v1.0.0")


WRITER = os.path.normpath(os.path.join(HERE, "..", "..", "bin", "build-kit-receipt"))


class TestTestReceipt(GateCase):
    def head(self):
        return subprocess.run(["git", "-C", self.repo, "rev-parse", "HEAD"], check=True,
                              capture_output=True, text=True).stdout.strip()

    def only(self, text):
        write(self.devlog, yes_line() + text)

    def test_full_receipt_for_head_passes(self):
        self.assertPasses("test-receipt", tag="v1.0.0")

    def test_sha7_receipt_passes(self):
        self.only(receipt_line(self.tip[:7]))
        self.assertPasses("test-receipt", tag="v1.0.0")

    def test_quick_receipt_fails(self):
        self.only(receipt_line(self.tip, scope="quick"))
        self.assertFails("test-receipt", tag="v1.0.0")

    def test_wrong_commit_fails(self):
        self.only(receipt_line(SHA))
        self.assertFails("test-receipt", tag="v1.0.0")
        self.only(receipt_line(self.tip))
        self.put("a.txt", "a")
        self.assertFails("test-receipt", tag="v1.0.0")

    def test_nonzero_exit_fails(self):
        for code in (1, -15):
            self.only(receipt_line(self.tip, exit_code=code))
            self.assertFails("test-receipt", tag="v1.0.0")

    def test_dirty_receipt_fails(self):
        self.only(receipt_line(self.tip, dirty=True))
        self.assertFails("test-receipt", tag="v1.0.0")

    def test_progress_line_mentioning_receipt_fails(self):
        self.only('- 2026-11-26 · session: x · project: demo · receipt full %s written · proof: commit %s\n'
                  % (self.tip, self.tip[:7]))
        self.assertFails("test-receipt", tag="v1.0.0")
        split = receipt_line(self.tip, summary="OK\nmore").replace("\n", "\n", 1)
        self.only(split)
        self.assertFails("test-receipt", tag="v1.0.0")

    def test_refusal_names_the_full_receipt_command(self):
        write(self.devlog, yes_line())
        text = self.assertFails("test-receipt", tag="v1.0.0")
        l = self.line(text, "test-receipt")
        self.assertIn("build-kit-receipt --scope full --devlog " + os.path.realpath(self.devlog), l)
        self.assertIn("-- make test", l)
        self.assertNotIn("yes_record.py exclude", l)

    def test_tracked_devlog_followup_commit_passes(self):
        write(os.path.join(self.repo, ".git", "info", "exclude"), "")
        self.git("add", "DEVLOG.md")
        self.git("commit", "-q", "-m", "track devlog")
        write(self.devlog, yes_line() + receipt_line(self.head()))
        self.commit("receipt")
        self.assertPasses("test-receipt", tag="v1.0.0")
        self.put("b.txt", "b")
        self.assertFails("test-receipt", tag="v1.0.0")

    def test_untracked_devlog_later_commit_fails(self):
        self.put("c.txt", "c")
        self.assertFails("test-receipt", tag="v1.0.0")

    def test_absent_without_tag(self):
        code, text = self.gate()
        self.assertNotIn("test-receipt:", text)

    def test_order_keeps_publish_yes_then_tag_commit(self):
        code, text = self.gate(tag="v1.0.0")
        labels = [l[6:].split(":")[0] for l in text.splitlines() if l[:4] in ("PASS", "FAIL")]
        self.assertLess(labels.index("test-receipt"), labels.index("publish-yes"))
        self.assertEqual(labels[labels.index("publish-yes") + 1], "tag-commit")

    def test_fresh_devlog_refusal_adds_exclude(self):
        write(os.path.join(self.repo, ".git", "info", "exclude"), "")
        os.remove(self.devlog)
        write(self.devlog, yes_line())
        l = self.line(self.assertFails("test-receipt", tag="v1.0.0"), "test-receipt")
        self.assertIn("yes_record.py exclude", l)
        self.assertIn("build-kit-receipt --scope full", l)

    def test_unborn_head_fails_cleanly(self):
        fresh = os.path.join(self.root, "unborn")
        os.makedirs(fresh)
        subprocess.run(["git", "init", "-q", "-b", "main", fresh], check=True)
        buf = io.StringIO()
        with contextlib.redirect_stdout(buf):
            publish_gate.main([fresh, "--tag", "v1.0.0"])
        text = buf.getvalue()
        self.assertIn("FAIL  test-receipt: cannot read HEAD", text)
        self.assertNotIn("crashed", self.line(text, "test-receipt"))
        self.assertNotIn("SKIP  test-receipt", text)

    def test_failing_git_call_refuses(self):
        # A DEVLOG-only commit after the receipt passes while git works; the same history refuses
        # when diff-tree exits non-zero, even though its output still names only DEVLOG.md.
        write(os.path.join(self.repo, ".git", "info", "exclude"), "")  # DEVLOG tracked here
        self.put("DEVLOG.md", "# demo DEVLOG\n")
        real = publish_gate.git
        ctx = types.SimpleNamespace(repo=self.repo, p=lambda *a: os.path.join(self.repo, *a))
        self.assertTrue(publish_gate._only_devlog_since(ctx, self.tip, self.head(), "DEVLOG.md"))

        def broken(ctx, *args):
            if args and args[0] == "diff-tree":
                return 1, "DEVLOG.md\n", "boom"
            return real(ctx, *args)

        with mock.patch.object(publish_gate, "git", broken):
            self.assertFalse(publish_gate._only_devlog_since(ctx, self.tip, self.head(), "DEVLOG.md"))

    @unittest.skipUnless(os.path.exists(WRITER), "receipt writer not in this checkout")
    def test_writer_line_is_accepted(self):
        write(self.devlog, yes_line())
        r = subprocess.run([sys.executable, WRITER, "--scope", "full", "--", "true"], cwd=self.repo,
                           capture_output=True, text=True)
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertPasses("test-receipt", tag="v1.0.0")
        self.assertPasses("clean-tree")
        write(self.devlog, yes_line())
        subprocess.run([sys.executable, WRITER, "--scope", "quick", "--", "true"], cwd=self.repo,
                       capture_output=True, text=True, check=True)
        self.assertFails("test-receipt", tag="v1.0.0")


class TestTagCommit(GateCase):
    def test_not_tagged_yet_passes(self):
        text = self.assertPasses("tag-commit", tag="v1.0.0")
        self.assertIn("not tagged yet", self.line(text, "tag-commit"))

    def test_tag_on_head_passes(self):
        self.mockfile("tagref_v1.0.0", json.dumps({"object": {"type": "tag", "sha": SHA2}}))
        self.mockfile("commit_v1.0.0", self.tip)
        text = self.assertPasses("tag-commit", tag="v1.0.0")
        self.assertIn(self.tip[:7], self.line(text, "tag-commit"))

    def test_tag_on_another_commit_fails_naming_both(self):
        self.mockfile("tagref_v1.0.0", json.dumps({"object": {"type": "commit", "sha": SHA}}))
        text = self.assertFails("tag-commit", tag="v1.0.0")
        self.assertIn(SHA[:7], self.line(text, "tag-commit"))
        self.assertIn(self.tip[:7], self.line(text, "tag-commit"))

    def test_other_gh_error_fails(self):
        self.mockfile("gh_garbage", "1")
        self.assertStatus(self.gate(tag="v1.0.0")[1], "tag-commit", "FAIL")

    def test_absent_without_tag_flag(self):
        code, text = self.gate()
        self.assertNotIn("tag-commit:", text)

    def test_runs_right_after_publish_yes(self):
        code, text = self.gate(tag="v1.0.0")
        labels = [l[6:].split(":")[0] for l in text.splitlines() if l[:4] in ("PASS", "FAIL")]
        self.assertEqual(labels[labels.index("publish-yes") + 1], "tag-commit")


class TestStore(GateCase):
    def house_store(self, plugins=None, raw=None):
        store = os.path.join(self.root, "house-store")
        path = os.path.join(store, "marketplace.json")
        write(path, raw if raw is not None else json.dumps({"plugins": plugins or []}))
        for cmd in (["init", "-q", "-b", "main"], ["config", "user.name", "T"],
                    ["config", "user.email", "t@example.com"], ["add", "marketplace.json"],
                    ["commit", "-q", "-m", "store"]):
            subprocess.run(["git", "-C", store] + cmd, check=True, capture_output=True)
        return path

    def gate_with_house_store(self, path):
        with mock.patch.dict(os.environ, {"SHIP_RAIL_HOUSE_STORE": path}):
            return self.gate(tag="v1.0.0", store=True)

    def test_house_store_valid_pin_passes(self):
        path = self.house_store([entry()])
        code, text = self.gate_with_house_store(path)
        self.assertStatus(text, "store:house", "PASS")
        self.assertEqual(code, 0, text)

    def test_house_store_stale_version_fails(self):
        path = self.house_store([entry(ref="v0.9.0")])
        code, text = self.gate_with_house_store(path)
        self.assertStatus(text, "store:house", "FAIL")
        self.assertIn("ref v0.9.0 != v1.0.0", self.line(text, "store:house"))
        self.assertEqual(code, 1)

    def test_house_store_wrong_sha_fails(self):
        path = self.house_store([entry(sha=SHA2)])
        code, text = self.gate_with_house_store(path)
        self.assertStatus(text, "store:house", "FAIL")
        self.assertIn("sha", self.line(text, "store:house"))
        self.assertEqual(code, 1)

    def test_house_store_missing_file_is_not_applicable(self):
        path = os.path.join(self.root, "missing-house-store", "marketplace.json")
        code, text = self.gate_with_house_store(path)
        self.assertNotIn("store:house:", text)
        self.assertEqual(code, 0, text)

    def test_house_store_malformed_json_fails(self):
        path = self.house_store(raw="{not json")
        code, text = self.gate_with_house_store(path)
        self.assertStatus(text, "store:house", "FAIL")
        self.assertIn("unparsable", self.line(text, "store:house"))
        self.assertEqual(code, 1)

    def test_house_store_room_not_listed_is_not_applicable(self):
        path = self.house_store([entry(name="other")])
        code, text = self.gate_with_house_store(path)
        self.assertNotIn("store:house:", text)
        self.assertEqual(code, 0, text)

    def test_house_store_manifest_only_path_fails(self):
        path = self.house_store([entry(path="stub")])
        code, text = self.gate_with_house_store(path)
        self.assertStatus(text, "store:house", "FAIL")
        self.assertIn("holds no plugin", self.line(text, "store:house"))
        self.assertEqual(code, 1)

    def test_house_store_path_with_skill_passes(self):
        path = self.house_store([entry(path="plugin")])
        code, text = self.gate_with_house_store(path)
        self.assertStatus(text, "store:house", "PASS")

    def test_house_store_no_path_key_unchanged(self):
        path = self.house_store([entry(path=None)])
        code, text = self.gate_with_house_store(path)
        self.assertStatus(text, "store:house", "PASS")
        self.assertEqual(code, 0, text)

    def test_house_store_escaping_or_absolute_path_fails(self):
        for bad in ("../x", "/tmp"):
            shutil.rmtree(os.path.join(self.root, "house-store"), True)
            path = self.house_store([entry(path=bad)])
            code, text = self.gate_with_house_store(path)
            self.assertStatus(text, "store:house", "FAIL")
            self.assertIn("not a folder inside the repo", self.line(text, "store:house"))

    def test_public_store_manifest_only_path_fails(self):
        write(os.path.join(self.store, ".claude-plugin/marketplace.json"),
              json.dumps({"plugins": [entry(path="stub")]}))
        text = self.assertFails("store:claude", tag="v1.0.0", store=True)
        self.assertIn("holds no plugin", self.line(text, "store:claude"))

    def test_real_plugin_dir_unit(self):
        pg = publish_gate
        d = tempfile.mkdtemp(prefix="rpd-")
        self.addCleanup(shutil.rmtree, d, True)
        def folder(name, files=(), dirs=()):
            base = os.path.join(d, name)
            os.makedirs(base)
            for f in files:
                write(os.path.join(base, f), "{}" if f.endswith("plugin.json") else "x")
            for x in dirs:
                os.makedirs(os.path.join(base, x))
            return base
        self.assertFalse(pg._real_plugin_dir(folder("a", [".claude-plugin/plugin.json"])))
        self.assertFalse(pg._real_plugin_dir(folder("b", [".claude-plugin/plugin.json"], ["skills"])))
        self.assertTrue(pg._real_plugin_dir(folder("c", [".claude-plugin/plugin.json", "hooks/hooks.json"])))
        self.assertTrue(pg._real_plugin_dir(folder("e", [".codex-plugin/plugin.json", "skills/a/SKILL.md"])))
        self.assertFalse(pg._real_plugin_dir(folder("f", ["skills/a/SKILL.md"])))
        self.assertTrue(pg._real_plugin_dir(folder("g", [".claude-plugin/plugin.json", ".mcp.json"])))
        h = folder("h")
        write(os.path.join(h, ".claude-plugin", "plugin.json"), json.dumps({"mcpServers": {"a": {}}}))
        self.assertTrue(pg._real_plugin_dir(h))
        i = folder("i")
        write(os.path.join(i, ".claude-plugin", "plugin.json"), json.dumps({"mcpServers": {}}))
        self.assertFalse(pg._real_plugin_dir(i))
        j = folder("j", [".mcp.json"])
        write(os.path.join(j, ".claude-plugin", "plugin.json"), "{not json")
        self.assertFalse(pg._real_plugin_dir(j))
        k = folder("k", [".claude-plugin/plugin.json", "skills/a/SKILL.md"])
        write(os.path.join(k, ".codex-plugin", "plugin.json"), "{not json")
        self.assertTrue(pg._real_plugin_dir(k))
        m = folder("m", ["skills/a/SKILL.md"])
        write(os.path.join(m, ".claude-plugin", "plugin.json"), "{not json")
        write(os.path.join(m, ".codex-plugin", "plugin.json"), "{not json")
        self.assertFalse(pg._real_plugin_dir(m))

    @unittest.skipUnless(hasattr(os, "symlink"), "no symlink support")
    def test_real_plugin_dir_ignores_symlinked_content(self):
        pg = publish_gate
        d = tempfile.mkdtemp(prefix="rpl-")
        out = tempfile.mkdtemp(prefix="rpl-out-")
        self.addCleanup(shutil.rmtree, d, True)
        self.addCleanup(shutil.rmtree, out, True)
        write(os.path.join(out, "file.md"), "x")
        write(os.path.join(out, "dir", "SKILL.md"), "x")
        write(os.path.join(out, "plugin.json"), "{}")
        def manifest(name):
            base = os.path.join(d, name)
            write(os.path.join(base, ".claude-plugin", "plugin.json"), "{}")
            return base
        a = manifest("a")
        os.makedirs(os.path.join(a, "skills", "x"))
        os.symlink(os.path.join(out, "file.md"), os.path.join(a, "skills", "x", "SKILL.md"))
        self.assertFalse(pg._real_plugin_dir(a))
        b = manifest("b")
        os.symlink(os.path.join(out, "dir"), os.path.join(b, "skills"))
        self.assertFalse(pg._real_plugin_dir(b))
        c = manifest("c")
        os.symlink(os.path.join(out, "file.md"), os.path.join(c, ".mcp.json"))
        self.assertFalse(pg._real_plugin_dir(c))
        e = os.path.join(d, "e")
        os.makedirs(os.path.join(e, ".claude-plugin"))
        os.symlink(os.path.join(out, "plugin.json"), os.path.join(e, ".claude-plugin", "plugin.json"))
        write(os.path.join(e, "skills", "x", "SKILL.md"), "x")
        self.assertFalse(pg._real_plugin_dir(e))
        f = manifest("f")
        write(os.path.join(f, "skills", "x", "SKILL.md"), "x")
        self.assertTrue(pg._real_plugin_dir(f))

    def test_pin_path_dot_forms_unit(self):
        d = tempfile.mkdtemp(prefix="pin-")
        self.addCleanup(shutil.rmtree, d, True)
        write(os.path.join(d, ".claude-plugin", "plugin.json"), "{}")
        write(os.path.join(d, "skills", "a", "SKILL.md"), "x")
        write(os.path.join(d, "plugin", ".claude-plugin", "plugin.json"), "{}")
        write(os.path.join(d, "plugin", "skills", "a", "SKILL.md"), "x")
        for p in (".", "./", "plugin", "./plugin"):
            self.assertIsNone(publish_gate._pin_path_problem({"path": p}, d), p)

    @unittest.skipUnless(hasattr(os, "symlink"), "no symlink support")
    def test_house_store_symlink_outside_repo_fails(self):
        out = tempfile.mkdtemp(prefix="outside-")
        self.addCleanup(shutil.rmtree, out, True)
        write(os.path.join(out, ".claude-plugin", "plugin.json"), "{}")
        write(os.path.join(out, "skills", "a", "SKILL.md"), "x")
        os.symlink(out, os.path.join(self.repo, "linkout"))
        path = self.house_store([entry(path="linkout")])
        code, text = self.gate_with_house_store(path)
        self.assertStatus(text, "store:house", "FAIL")
        self.assertIn("goes through a link", self.line(text, "store:house"))   # read at the pinned sha, a link is a link

    @unittest.skipUnless(hasattr(os, "symlink"), "no symlink support")
    def test_house_store_symlink_inside_repo_fails(self):
        os.symlink(os.path.join(self.repo, "plugin"), os.path.join(self.repo, "linkin"))
        path = self.house_store([entry(path="linkin")])
        code, text = self.gate_with_house_store(path)
        self.assertStatus(text, "store:house", "FAIL")
        self.assertIn("goes through a link", self.line(text, "store:house"))

    def test_codex_store_manifest_only_path_fails(self):
        write(os.path.join(self.store, ".agents/plugins/marketplace.json"),
              json.dumps({"plugins": [entry(path="stub")]}))
        text = self.assertFails("store:codex", tag="v1.0.0", store=True)
        self.assertIn("holds no plugin", self.line(text, "store:codex"))

    # -- the plugin path is checked at the PINNED SHA, not in the local checkout
    def tree_json(self, *paths):
        ents = [{"path": q, "mode": "100644", "type": "blob"} for q in paths]
        return json.dumps({"tree": ents, "truncated": False})

    def test_pin_path_present_at_sha_passes_through_the_api(self):
        self.mockfile("tree_" + SHA, self.tree_json(
            "plugin/.claude-plugin/plugin.json", "plugin/skills/x/SKILL.md"))
        text = self.assertPasses("store:claude", tag="v1.0.0", store=True)
        self.assertStatus(text, "store:codex", "PASS")

    def test_pin_path_absent_at_sha_fails_even_if_present_locally(self):
        # the local checkout still holds plugin/, but the pinned commit does not
        self.assertTrue(os.path.isfile(os.path.join(self.repo, "plugin", ".mcp.json")))
        self.mockfile("tree_" + SHA, self.tree_json("README.md", "stub/.claude-plugin/plugin.json"))
        text = self.assertFails("store:claude", tag="v1.0.0", store=True)
        self.assertIn("does not exist at the pinned sha", self.line(text, "store:claude"))
        self.assertStatus(text, "store:codex", "FAIL")

    def test_pin_path_manifest_missing_at_sha_fails(self):
        self.mockfile("tree_" + SHA, self.tree_json("plugin/skills/x/SKILL.md"))
        text = self.assertFails("store:claude", tag="v1.0.0", store=True)
        self.assertIn("holds no plugin at the pinned sha", self.line(text, "store:claude"))

    def test_pin_path_manifest_only_at_sha_fails(self):
        self.mockfile("tree_" + SHA, self.tree_json("plugin/.claude-plugin/plugin.json"))
        text = self.assertFails("store:claude", tag="v1.0.0", store=True)
        self.assertIn("holds no plugin at the pinned sha", self.line(text, "store:claude"))

    def test_pin_path_unreadable_tree_fails_closed(self):
        self.mockfile("tree_" + SHA, "not json")
        text = self.assertFails("store:claude", tag="v1.0.0", store=True)
        self.assertIn("cannot read the tree", self.line(text, "store:claude"))

    def local_sha_without_plugin(self):
        """A real commit in the local clone that lacks plugin/, while the working tree still holds it."""
        self.git("rm", "-r", "-q", "plugin")
        self.git("-c", "user.name=T", "-c", "user.email=t@example.com", "commit", "-q", "-m", "no plugin")
        sha = subprocess.run(["git", "-C", self.repo, "rev-parse", "HEAD"], capture_output=True,
                             text=True).stdout.strip()
        self.git("checkout", "-q", "HEAD~1", "--", "plugin")   # present locally again
        self.assertTrue(os.path.isfile(os.path.join(self.repo, "plugin", ".mcp.json")))
        return sha

    def test_pin_path_absent_in_local_git_at_sha_fails_though_present_in_working_tree(self):
        sha = self.local_sha_without_plugin()
        self.mockfile("commit_v1.0.0", sha + "\n")
        for rel in (".claude-plugin/marketplace.json", ".agents/plugins/marketplace.json"):
            write(os.path.join(self.store, rel), json.dumps({"plugins": [entry(sha=sha)]}))
        self.commit_store()
        text = self.assertFails("store:claude", tag="v1.0.0", store=True)
        self.assertIn("does not exist at the pinned sha", self.line(text, "store:claude"))

    def test_pin_path_present_in_local_git_at_sha_passes(self):
        sha = self.tip
        self.mockfile("commit_v1.0.0", sha + "\n")
        for rel in (".claude-plugin/marketplace.json", ".agents/plugins/marketplace.json"):
            write(os.path.join(self.store, rel), json.dumps({"plugins": [entry(sha=sha)]}))
        self.commit_store()
        self.assertPasses("store:claude", tag="v1.0.0", store=True)

    def test_both_lists_correct_passes(self):
        text = self.assertPasses("store:claude", tag="v1.0.0", store=True)
        self.assertStatus(text, "store:codex", "PASS")

    def test_newest_tag_used_without_tag_flag(self):
        self.mockfile("tags.json", '[{"name":"v1.0.0"},{"name":"nightly"}]\n[{"name":"v1.10.0"},{"name":"v1.9.0"}]')
        self.mockfile("commit_v1.10.0", SHA2)
        self.mockfile("release_v1.10.0", '{"draft": false, "prerelease": false}')
        for rel in (".claude-plugin/marketplace.json", ".agents/plugins/marketplace.json"):
            write(os.path.join(self.store, rel), json.dumps({"plugins": [entry("v1.10.0", SHA2)]}))
        self.commit_store()
        code, text = self.gate(store=True)
        self.assertStatus(text, "store:claude", "PASS")
        self.assertStatus(text, "store:codex", "PASS")

    def test_missing_from_codex_list_fails(self):
        write(os.path.join(self.store, ".agents/plugins/marketplace.json"),
              json.dumps({"plugins": [entry(name="other")]}))
        self.assertPasses("store:claude", tag="v1.0.0", store=True)
        self.assertFails("store:codex", tag="v1.0.0", store=True)

    def test_wrong_sha_fails(self):
        write(os.path.join(self.store, ".claude-plugin/marketplace.json"),
              json.dumps({"plugins": [entry(sha=SHA2)]}))
        text = self.assertFails("store:claude", tag="v1.0.0", store=True)
        self.assertIn("sha", self.line(text, "store:claude"))

    def test_wrong_ref_fails(self):
        write(os.path.join(self.store, ".agents/plugins/marketplace.json"),
              json.dumps({"plugins": [entry(ref="v0.9.0")]}))
        text = self.assertFails("store:codex", tag="v1.0.0", store=True)
        self.assertIn("ref", self.line(text, "store:codex"))

    def test_duplicate_entry_fails(self):
        write(os.path.join(self.store, ".claude-plugin/marketplace.json"),
              json.dumps({"plugins": [entry(), entry()]}))
        self.assertFails("store:claude", tag="v1.0.0", store=True)

    def test_uncommitted_store_file_fails(self):
        write(os.path.join(self.store, ".claude-plugin/marketplace.json"),
              json.dumps({"plugins": [entry(), {"name": "x"}]}))
        text = self.assertFails("store:claude", tag="v1.0.0", store=True)
        self.assertIn("uncommitted", self.line(text, "store:claude"))
        self.assertStatus(text, "store:codex", "PASS")

    def test_untracked_store_file_fails(self):
        subprocess.run(["git", "-C", self.store, "rm", "-q", "--cached", ".agents/plugins/marketplace.json"],
                       check=True, capture_output=True)
        subprocess.run(["git", "-C", self.store, "commit", "-q", "-m", "x"], check=True, capture_output=True)
        text = self.assertFails("store:codex", tag="v1.0.0", store=True)
        self.assertIn("not tracked", self.line(text, "store:codex"))

    def test_missing_store_file_fails(self):
        os.remove(os.path.join(self.store, ".agents/plugins/marketplace.json"))
        self.assertFails("store:codex", tag="v1.0.0", store=True)

    def test_unparsable_store_file_fails(self):
        write(os.path.join(self.store, ".claude-plugin/marketplace.json"), "{not json")
        self.assertFails("store:claude", tag="v1.0.0", store=True)

    def test_unreleased_bare_tag_fails(self):
        os.remove(os.path.join(self.mock, "release_v1.0.0"))
        text = self.assertFails("store:claude", tag="v1.0.0", store=True)
        self.assertIn("Release", self.line(text, "store:claude"))

    def test_draft_or_prerelease_fails(self):
        for body in ({"draft": True, "prerelease": False}, {"draft": False, "prerelease": True}):
            self.mockfile("release_v1.0.0", json.dumps(body))
            self.assertFails("store:claude", tag="v1.0.0", store=True)

    def test_tag_unresolvable_fails(self):
        os.remove(os.path.join(self.mock, "commit_v1.0.0"))
        self.assertFails("store:claude", tag="v1.0.0", store=True)


SENTINEL = "SECRET-INDEX-SENTINEL-4f9a"
# real timestamp.py status: summary lines, then one indented line per repo
REAL_OK = ("indexed: 3\nstamped: 3\npending: 3\nconfirmed: 0\nunstamped: 0\n"
           "  demo: indexed=3 stamped=3 pending=3 confirmed=0 unstamped=0")


class TestReleaseProof(GateCase):
    def setUp(self):
        super().setUp()
        self.proof = os.path.join(self.root, "proof")
        self.scripts = os.path.join(self.root, "proof-scripts")
        self.folder = os.path.join(self.proof, "demo", "v1.0.0")
        write(os.path.join(self.folder, "index.json"), '{"k": "%s"}' % SENTINEL)
        write(os.path.join(self.folder, "record.hash.ots"), "ots-bytes")
        self.status(REAL_OK)
        p = mock.patch.dict(os.environ, {"SHIP_RAIL_PROOF_DIR": self.proof,
                                         "SHIP_RAIL_PROOF_SCRIPTS": self.scripts})
        p.start()
        self.addCleanup(p.stop)

    def status(self, text):
        write(os.path.join(self.scripts, "timestamp.py"),
              "import sys\nassert sys.argv[1:] == ['status']\nprint(%r)\n" % text)

    def proof_gate(self):
        return self.gate(tag="v1.0.0", after_release=True)

    def test_present_and_stamped_passes(self):
        code, text = self.proof_gate()
        self.assertStatus(text, "release-proof", "PASS")
        self.assertEqual(self.line(text, "release-proof").count("\n"), 0)

    def test_it_is_the_last_check(self):
        code, text = self.proof_gate()
        labels = [l[6:].split(":")[0] for l in text.splitlines() if l[:4] in ("PASS", "FAIL")]
        self.assertEqual(labels[-1], "release-proof")

    def test_index_missing_fails(self):
        os.remove(os.path.join(self.folder, "index.json"))
        text = self.assertFails("release-proof", tag="v1.0.0", after_release=True)
        self.assertIn("index.json missing", self.line(text, "release-proof"))

    def test_ots_missing_fails(self):
        os.remove(os.path.join(self.folder, "record.hash.ots"))
        text = self.assertFails("release-proof", tag="v1.0.0", after_release=True)
        self.assertIn("record.hash.ots missing", self.line(text, "release-proof"))

    def test_empty_file_fails(self):
        write(os.path.join(self.folder, "record.hash.ots"), "")
        text = self.assertFails("release-proof", tag="v1.0.0", after_release=True)
        self.assertIn("empty", self.line(text, "release-proof"))

    def test_unstamped_fails(self):
        self.status("  demo: indexed=3 stamped=1 pending=1 confirmed=0 unstamped=2")
        self.assertFails("release-proof", tag="v1.0.0", after_release=True)

    def test_unstamped_zero_prefix_of_larger_number_fails(self):
        self.status("  demo: indexed=5 stamped=0 pending=0 confirmed=0 unstamped=05")
        self.assertFails("release-proof", tag="v1.0.0", after_release=True)

    def test_status_script_missing_fails(self):
        os.remove(os.path.join(self.scripts, "timestamp.py"))
        text = self.assertFails("release-proof", tag="v1.0.0", after_release=True)
        self.assertIn("timestamp.py not found", self.line(text, "release-proof"))

    def test_status_script_nonzero_fails(self):
        write(os.path.join(self.scripts, "timestamp.py"), "import sys\nprint('  demo: indexed=1 unstamped=0')\nsys.exit(3)\n")
        self.assertFails("release-proof", tag="v1.0.0", after_release=True)

    def test_no_line_for_repo_fails(self):
        self.status("  other: indexed=1 unstamped=0")
        text = self.assertFails("release-proof", tag="v1.0.0", after_release=True)
        self.assertIn("no line for demo", self.line(text, "release-proof"))

    def test_dotted_sibling_does_not_match(self):
        self.status("  demo.core: indexed=1 stamped=1 pending=1 confirmed=0 unstamped=0")
        text = self.assertFails("release-proof", tag="v1.0.0", after_release=True)
        self.assertIn("no line for demo", self.line(text, "release-proof"))

    def test_summary_line_does_not_match_reserved_name(self):
        # a repo named like a summary key must not be satisfied by the summary line
        self.status("indexed: 3\nunstamped: 0\n  other: indexed=1 unstamped=0")
        self.assertFails("release-proof", tag="v1.0.0", after_release=True)

    def test_status_reads_the_folder_the_gate_checked(self):
        # only SHIP_RAIL_PROOF_DIR set: timestamp.py must be handed the same folder
        write(os.path.join(self.scripts, "timestamp.py"),
              "import os\nprint('  demo: indexed=1 unstamped=0' if os.environ.get('SOLANCE_FP_DIR') == %r "
              "else '  demo: indexed=1 unstamped=9')\n" % self.proof)
        with mock.patch.dict(os.environ):
            os.environ.pop("SOLANCE_FP_DIR", None)
            code, text = self.proof_gate()
        self.assertStatus(text, "release-proof", "PASS")

    def test_solance_fp_dir_alone_sets_the_proof_folder(self):
        with mock.patch.dict(os.environ):
            os.environ.pop("SHIP_RAIL_PROOF_DIR")
            os.environ["SOLANCE_FP_DIR"] = self.proof
            code, text = self.proof_gate()
        self.assertStatus(text, "release-proof", "PASS")

    def test_after_release_without_tag_exits_two(self):
        with contextlib.redirect_stderr(io.StringIO()):
            self.assertEqual(publish_gate.main([self.repo, "--after-release"]), 2)

    def test_check_absent_without_flag(self):
        code, text = self.gate(tag="v1.0.0")
        self.assertNotIn("release-proof:", text)

    def test_index_content_never_printed(self):
        out, err = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            publish_gate.main([self.repo, "--tag", "v1.0.0", "--after-release"])
        self.assertNotIn(SENTINEL, out.getvalue() + err.getvalue())
        os.remove(os.path.join(self.scripts, "timestamp.py"))
        out, err = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            publish_gate.main([self.repo, "--tag", "v1.0.0", "--after-release"])
        self.assertNotIn(SENTINEL, out.getvalue() + err.getvalue())


class TestTestsOncePerCandidate(GateCase):
    """The gate owns the suite run: the first gate call on a commit runs `make test`, later calls on
    the same commit reuse that result. Reuse needs a record the gate itself wrote, with the same repo,
    sha, command and a recorded exit 0, and a clean tree now. Anything else runs the suite."""

    def setUp(self):
        super().setUp()
        self.counter = os.path.join(self.root, "counter")
        write(self.counter, "")
        self.make_suite("echo 'Ran 3 tests'; echo OK")
        self.record = subprocess.run(["git", "-C", self.repo, "rev-parse", "--absolute-git-dir"],
                                     capture_output=True, text=True).stdout.strip() + "/ship-rail/tests.json"

    def make_suite(self, body):
        self.put("Makefile", "test:\n\t@echo x >> %s; %s\n" % (self.counter, body))
        self.runs_before = self.runs()

    def runs(self):
        with open(self.counter) as f:
            return len(f.read().split())

    def new_runs(self):
        return self.runs() - self.runs_before

    def rec(self):
        with open(self.record) as f:
            return json.load(f)

    def set_rec(self, **kw):
        d = self.rec()
        d.update(kw)
        write(self.record, json.dumps(d))

    def test_second_gate_call_on_same_commit_reuses_the_run(self):
        self.assertPasses("tests")
        text = self.assertPasses("tests")
        self.assertEqual(self.new_runs(), 1)
        self.assertIn("reused", self.line(text, "tests"))
        self.assertIn("Ran 3 tests", self.line(text, "tests"))

    def test_suite_env_hides_credentials_and_sockets(self):
        out = os.path.join(self.root, "suite-env")
        self.make_suite("env > %s; echo 'Ran 3 tests'; echo OK" % out)
        secrets = {"GITHUB_TOKEN": "ghp_x", "SSH_AUTH_SOCK": "/tmp/agent.sock", "ANTHROPIC_API_KEY": "sk-x",
                   "AWS_SECRET_ACCESS_KEY": "aws-x", "GH_TOKEN": "gh-x"}
        with mock.patch.dict(os.environ, secrets):
            self.assertPasses("tests")
        with open(out) as f:
            seen = dict(l.split("=", 1) for l in f.read().splitlines() if "=" in l)
        for k in secrets:
            self.assertNotIn(k, seen)
        self.assertNotIn("ghp_x", "".join(seen.values()))
        self.assertIn("PATH", seen)
        self.assertIn("HOME", seen)
        self.assertEqual(seen.get("GIT_TERMINAL_PROMPT"), "0")

    def test_suite_env_function_drops_make_flags_and_keeps_allowlist(self):
        with mock.patch.dict(os.environ, {"MAKEFLAGS": "-n", "OPENAI_API_KEY": "x", "FOO_PASSWORD": "x",
                                          "LANG": "C"}):
            env = publish_gate._suite_env()
        for k in ("MAKEFLAGS", "OPENAI_API_KEY", "FOO_PASSWORD"):
            self.assertNotIn(k, env)
        self.assertEqual(env["LANG"], "C")

    def test_six_gate_calls_run_the_suite_once(self):
        for kw in ({}, {"tag": "v1.0.0"}, {"tag": "v1.0.0", "store": True}, {"tag": "v1.0.0"}, {}, {}):
            self.gate(**kw)
        self.assertEqual(self.new_runs(), 1)

    def test_new_commit_runs_again(self):
        self.assertPasses("tests")
        self.put("a.txt", "a")
        self.assertPasses("tests")
        self.assertEqual(self.new_runs(), 2)

    def test_dirty_tree_runs_again(self):
        self.assertPasses("tests")
        write(os.path.join(self.repo, "dirty.txt"), "x")
        self.gate()
        self.assertEqual(self.new_runs(), 2)

    def test_dirty_tree_with_failing_suite_fails_not_reused(self):
        self.assertPasses("tests")
        write(os.path.join(self.repo, "Makefile"), "test:\n\t@echo x >> %s; exit 1\n" % self.counter)
        self.assertFails("tests")

    def test_dirty_tree_pass_is_not_reused_on_the_clean_commit(self):
        # suite passes only while an uncommitted file exists; the pass must not certify the clean commit
        self.put("Makefile", "test:\n\t@echo x >> %s; test -f dirty.txt\n" % self.counter)
        write(os.path.join(self.repo, "dirty.txt"), "x")
        self.gate()
        self.assertFalse(os.path.exists(self.record))
        os.remove(os.path.join(self.repo, "dirty.txt"))
        self.assertFails("tests")
        self.assertEqual(self.new_runs(), 2)

    def test_suite_that_dirties_the_tree_leaves_no_reusable_record(self):
        self.make_suite("echo dirty >> README.md; echo OK")
        self.gate()
        self.git("checkout", "--", ".")
        self.assertPasses("tests")
        self.assertEqual(self.new_runs(), 2)

    def test_missing_record_runs(self):
        self.assertPasses("tests")
        os.remove(self.record)
        self.assertPasses("tests")
        self.assertEqual(self.new_runs(), 2)

    def test_unreadable_record_runs(self):
        self.assertPasses("tests")
        write(self.record, "{not json")
        self.assertPasses("tests")
        self.assertEqual(self.new_runs(), 2)

    def test_record_that_is_not_an_object_runs(self):
        self.assertPasses("tests")
        write(self.record, "[0]")
        self.assertPasses("tests")
        self.assertEqual(self.new_runs(), 2)

    def test_record_for_another_sha_runs(self):
        self.assertPasses("tests")
        self.set_rec(sha="c" * 40)
        self.assertPasses("tests")
        self.assertEqual(self.new_runs(), 2)

    def test_record_for_another_command_runs(self):
        self.assertPasses("tests")
        self.set_rec(cmd=["npm", "test"])
        self.assertPasses("tests")
        self.assertEqual(self.new_runs(), 2)

    def test_record_for_another_repo_path_runs(self):
        self.assertPasses("tests")
        self.set_rec(repo="/somewhere/else")
        self.assertPasses("tests")
        self.assertEqual(self.new_runs(), 2)

    def test_receipt_is_keyed_to_the_environment(self):
        # a local PASS must not stand in for a run under CI=1, another NODE_ENV or another PATH
        self.assertPasses("tests")
        self.assertPasses("tests")
        self.assertEqual(self.new_runs(), 1)             # same environment: reused
        for var, val in (("CI", "1"), ("NODE_ENV", "production")):
            with mock.patch.dict(os.environ, {var: val}):
                self.assertPasses("tests")
                self.assertEqual(self.rec()["env"]["vars"][var], val)
                self.assertPasses("tests")               # and reused again inside that environment
        self.assertEqual(self.new_runs(), 3)
        with mock.patch.dict(os.environ, {"PATH": os.environ["PATH"] + os.pathsep + self.root}):
            self.assertPasses("tests")
        self.assertEqual(self.new_runs(), 4)

    def test_dry_run_makeflags_cannot_fake_a_pass(self):
        # MAKEFLAGS=-n makes `make` exit 0 without running the recipe; the gate must run the suite for real
        with mock.patch.dict(os.environ, {"MAKEFLAGS": "-n"}):
            self.assertPasses("tests")
        self.assertEqual(self.new_runs(), 1)
        self.assertEqual(self.rec()["exit"], 0)

    def test_receipt_is_keyed_to_the_tool_versions(self):
        self.assertPasses("tests")
        env = self.rec()["env"]
        env["tools"]["python3"] = ["/somewhere/else/python3", "Python 0.0"]
        self.set_rec(env=env)
        self.assertPasses("tests")
        self.assertEqual(self.new_runs(), 2)

    def test_record_without_env_runs(self):
        self.assertPasses("tests")
        d = self.rec()
        del d["env"]
        write(self.record, json.dumps(d))
        self.assertPasses("tests")
        self.assertEqual(self.new_runs(), 2)

    def test_record_without_exit_zero_runs(self):
        self.assertPasses("tests")
        for bad in (1, "0", None, False, True):
            self.set_rec(exit=bad)
            self.assertPasses("tests")
        self.assertEqual(self.new_runs(), 6)

    def test_failing_suite_is_fail_and_recorded_fail_is_never_reused(self):
        self.make_suite("exit 3")
        self.assertFails("tests")
        self.assertFails("tests")
        self.assertEqual(self.new_runs(), 2)
        self.assertEqual(self.rec()["exit"], 2)  # make reports a failed recipe as 2

    def test_pass_after_recorded_fail_says_so(self):
        self.make_suite("[ -f %s/ok ] || exit 1; echo 'Ran 3 tests'" % self.root)
        self.assertFails("tests")
        write(os.path.join(self.root, "ok"), "")
        text = self.assertPasses("tests")
        self.assertIn("earlier run on this commit failed", self.line(text, "tests"))

    def test_gate_with_no_record_writes_one_after_a_real_run(self):
        self.assertFalse(os.path.exists(self.record))
        self.assertPasses("tests")
        r = self.rec()
        self.assertEqual((r["sha"], r["exit"], r["cmd"]), (self.tip_now(), 0, ["make", "test"]))
        self.assertEqual(os.path.realpath(r["repo"]), os.path.realpath(self.repo))
        self.assertIn("Ran 3 tests", r["ran"])

    def tip_now(self):
        return subprocess.run(["git", "-C", self.repo, "rev-parse", "HEAD"], capture_output=True,
                              text=True).stdout.strip()

    def test_record_is_not_tracked_or_visible_to_the_tree(self):
        self.assertPasses("tests")
        self.assertPasses("clean-tree-after-tests")
        status = subprocess.run(["git", "-C", self.repo, "status", "--porcelain"], capture_output=True,
                                text=True).stdout
        self.assertEqual(status.strip(), "")

    def test_each_phase_blocks_on_a_failing_suite_despite_an_old_pass(self):
        self.assertPasses("tests")                      # a passing record exists for the old sha
        self.make_suite("exit 1")                       # a new commit now fails
        self.mockfile("runs.json", json.dumps([{"name": "test", "conclusion": "success", "status": "completed",
                                                 "headSha": self.tip_now()}]))
        for kw in ({}, {"tag": "v1.0.0"}, {"tag": "v1.0.0", "store": True}):
            code, text = self.gate(**kw)
            self.assertEqual(code, 1, text)
            self.assertStatus(text, "tests", "FAIL")
        code, text = self.gate(tag="v1.0.0", after_release=True)
        self.assertEqual(code, 1, text)
        self.assertStatus(text, "tests", "FAIL")

    def test_after_release_phase_keeps_ci_green_independent_of_the_record(self):
        self.assertPasses("tests")
        self.mockfile("runs.json", json.dumps([{"name": "test", "conclusion": "failure", "status": "completed",
                                                 "headSha": self.tip_now()}]))
        text = self.assertFails("ci-green", tag="v1.0.0", after_release=True)
        self.assertStatus(text, "tests", "PASS")

    def test_after_release_fails_with_failed_record_even_if_gate_reused_nothing(self):
        self.make_suite("exit 1")
        self.assertFails("tests", tag="v1.0.0", after_release=True)

    def test_package_json_command_is_recorded_and_reused(self):
        self.drop("Makefile")
        self.put("package.json", json.dumps({"scripts": {"test": "echo x >> %s; echo ok" % self.counter}}))
        self.runs_before = self.runs()
        with mock.patch.object(publish_gate, "run", wraps=publish_gate.run) as r:
            self.gate()
            self.gate()
        npm = [c for c in r.call_args_list if c.args and c.args[0][:1] == ["npm"]]
        self.assertEqual(len(npm), 1)
        self.assertEqual(self.new_runs(), 1)

    def test_ignored_dependency_change_or_removal_runs_again(self):
        self.put(".gitignore", "node_modules/\n")
        write(os.path.join(self.repo, "node_modules", "dep", "index.js"), "1")
        self.assertPasses("tests")
        self.assertPasses("tests")
        self.assertEqual(self.new_runs(), 1)
        write(os.path.join(self.repo, "node_modules", "other.js"), "2")
        self.assertPasses("tests")
        self.assertEqual(self.new_runs(), 2)
        shutil.rmtree(os.path.join(self.repo, "node_modules"))
        self.assertPasses("tests")
        self.assertEqual(self.new_runs(), 3)

    def test_ignored_file_mode_change_runs_again(self):  # review P2: the fingerprint once ignored the mode
        self.put(".gitignore", "node_modules/\n")
        f = os.path.join(self.repo, "node_modules", "bin.js")
        write(f, "1")
        self.assertPasses("tests")
        os.chmod(f, 0o755)
        self.assertPasses("tests")
        self.assertEqual(self.new_runs(), 2)

    def test_nested_ignored_file_edit_runs_again_and_can_fail(self):
        self.put(".gitignore", "node_modules/\n")
        nested = os.path.join(self.repo, "node_modules", "pkg", "index.js")
        write(nested, "good")
        self.make_suite("grep -q good node_modules/pkg/index.js && echo 'Ran 3 tests'")
        self.assertPasses("tests")
        self.assertPasses("tests")
        self.assertEqual(self.new_runs(), 1)
        write(nested, "bad edit")
        self.assertFails("tests")
        self.assertEqual(self.new_runs(), 2)

    def test_ignored_symlink_target_edit_or_removal_runs_again(self):
        self.put(".gitignore", "node_modules/\n")
        out_dir = tempfile.mkdtemp(prefix="symtarget-")
        self.addCleanup(shutil.rmtree, out_dir, True)
        outside = os.path.join(out_dir, "real.js")
        write(outside, "good")
        os.makedirs(os.path.join(self.repo, "node_modules"))
        os.symlink(outside, os.path.join(self.repo, "node_modules", "link.js"))
        self.assertPasses("tests")
        self.assertPasses("tests")
        self.assertEqual(self.new_runs(), 1)
        write(outside, "a longer edit")
        self.assertPasses("tests")
        self.assertEqual(self.new_runs(), 2)
        os.unlink(outside)                       # dangling link: target cannot be stat'd, so no reuse
        self.assertPasses("tests")
        self.assertPasses("tests")
        self.assertEqual(self.new_runs(), 4)

    def test_fingerprint_error_means_no_reuse(self):
        self.assertPasses("tests")
        with mock.patch.object(publish_gate, "_ignored_fingerprint", return_value=None):
            self.assertPasses("tests")
        self.assertEqual(self.new_runs(), 2)

    def test_record_write_uses_a_unique_temp_and_leaves_no_leftovers(self):
        self.assertPasses("tests")
        d = os.path.dirname(self.record)
        with mock.patch.object(publish_gate.os, "replace", side_effect=OSError("x")):
            publish_gate._write_tests_record(self.record, {"a": 1})
        self.assertEqual(os.listdir(d), ["tests.json"])
        publish_gate._write_tests_record(self.record, {"a": 1})
        self.assertEqual(self.rec(), {"a": 1})
        self.assertEqual(os.listdir(d), ["tests.json"])

    def test_devlog_and_test_cache_files_stay_out_of_the_fingerprint(self):
        self.put(".gitignore", "DEVLOG.md\n__pycache__/\nnode_modules/\n")
        write(os.path.join(self.repo, "DEVLOG.md"), "one\n")
        self.make_suite("mkdir -p pkg/__pycache__; echo x > pkg/__pycache__/a.pyc; echo 'Ran 3 tests'")
        self.assertPasses("tests")
        self.assertTrue(os.path.isfile(self.record))          # (b) a run that made cache files still wrote a record
        with open(os.path.join(self.repo, "DEVLOG.md"), "a") as fh:
            fh.write("two\n")
        self.assertPasses("tests")                             # (a) a DEVLOG line does not force a rerun
        self.assertEqual(self.new_runs(), 1)
        write(os.path.join(self.repo, "node_modules", "x.js"), "1")
        self.assertPasses("tests")                             # (c) any other ignored file still does
        self.assertEqual(self.new_runs(), 2)


class TestReceiptFullCmd(TestTestReceipt):
    def kit(self, full_cmd):
        write(os.path.join(self.repo, ".build-kit.json"), json.dumps({"verify": {"fullCmd": full_cmd}}))

    def test_matching_cmd_passes_including_sh_wrapper_and_quotes(self):
        self.kit("make test")
        self.assertPasses("test-receipt", tag="v1.0.0")
        self.only(receipt_line(self.tip, cmd="/bin/sh -c 'make test'"))
        self.assertPasses("test-receipt", tag="v1.0.0")

    def test_other_cmd_fails_naming_the_expected_one(self):
        self.kit("make test")
        self.only(receipt_line(self.tip, cmd="true"))
        l = self.line(self.assertFails("test-receipt", tag="v1.0.0"), "test-receipt")
        self.assertIn("'make test'", l)

    def test_no_full_cmd_passes_with_a_note(self):
        l = self.line(self.assertPasses("test-receipt", tag="v1.0.0"), "test-receipt")
        self.assertIn("receipt command not checked: no verify.fullCmd in .build-kit.json", l)

    def test_symlinked_kit_file_is_not_read(self):
        other = os.path.join(self.root, "other.json")
        write(other, json.dumps({"verify": {"fullCmd": "nope"}}))
        os.symlink(other, os.path.join(self.repo, ".build-kit.json"))
        self.assertPasses("test-receipt", tag="v1.0.0")


class TestHouseRulesOff(GateCase):
    """A scratch MIT repo with house rules off and no owner: no PolyForm, notice or copyright demands."""

    def setUp(self):
        super().setUp()
        p = mock.patch.dict(os.environ)
        p.start()
        self.addCleanup(p.stop)
        for k in ("SHIP_RAIL_HOUSE_RULES", "SHIP_RAIL_OWNER", "SHIP_RAIL_TEMPLATE"):
            os.environ.pop(k, None)
        write(os.path.join(self.repo, "LICENSE"), "MIT License\n")
        self.drop("LICENSE.md")
        self.drop("NOTICE.md")
        self.git("remote", "set-url", "origin", "https://github.com/anyone/demo.git")

    def test_any_owner_origin_and_a_licence_file_pass(self):
        self.assertPasses("origin")
        self.assertPasses("licence-notice")
        self.git("remote", "set-url", "--push", "origin", "https://github.com/else/demo.git")
        self.assertFails("origin")

    def test_no_licence_file_fails(self):
        self.drop("LICENSE")
        self.assertFails("licence-notice")

    def test_a_default_branch_other_than_main_passes(self):
        self.git("checkout", "-q", "-b", "trunk")
        self.assertFails("branch")
        self.git("update-ref", "refs/remotes/origin/trunk", "HEAD")
        self.git("symbolic-ref", "refs/remotes/origin/HEAD", "refs/remotes/origin/trunk")
        self.assertPasses("branch")

    def test_release_check_asks_only_for_a_licence_file(self):
        import release_check
        write(os.path.join(self.repo, "main.py"), "x = 1\n")
        res = {n: ok for n, ok, _ in release_check.check(__import__("pathlib").Path(self.repo), "demo", False)}
        self.assertTrue(res["licence: a LICENSE, LICENSE.md or LICENSE.txt file exists at the repo root"])
        self.assertFalse([n for n in res if "PolyForm" in n or "Required Notice" in n or "copyright line" in n])

    def test_release_check_house_rules_on_keeps_the_house_rules(self):
        import release_check
        with mock.patch.dict(os.environ, {"SHIP_RAIL_HOUSE_RULES": "1"}):
            names = [n for n, _, _ in release_check.check(__import__("pathlib").Path(self.repo), "demo", False)]
        self.assertIn("credit: copyright line at the top of every source file", names)
        self.assertTrue([n for n in names if "PolyForm" in n])



class CommandServerAllowlistTest(unittest.TestCase):
    """command_problems: fixed allowlists for env, env_vars, --route and the antechamber engine pin."""

    OWN = "git+https://github.com/SolanceLab/demo@v1.2.3"
    ENGINE = "git+https://github.com/SolanceLab/antechamber@v2.0.0"

    def problems(self, entry, bundle=False, name="srv"):
        import release_check
        return release_check.command_problems(name, entry, "demo", "1.2.3", bundle, 1)

    def entry(self, args=None, **extra):
        return {"command": "uvx", "args": args or ["--from", self.OWN, "demo-mcp"], **extra}

    def assertRefused(self, entry, hidden=None, **kw):
        bad = self.problems(entry, **kw)
        self.assertTrue(bad, entry)
        if hidden is not None:
            self.assertNotIn(hidden, "; ".join(bad))
        return bad

    # passes: the real rooms
    def test_own_room_plain_passes(self):
        self.assertEqual(self.problems(self.entry()), [])

    def test_antechamber_room_env_passes(self):
        self.assertEqual(self.problems(self.entry(env={"ANTECHAMBER_APP": "claude-code"})), [])

    def test_codex_room_env_and_env_vars_pass(self):
        e = self.entry(env={"ANTECHAMBER_APP": "codex"}, env_vars=["CODEX_HOME", "ANTECHAMBER_AGENT"])
        self.assertEqual(self.problems(e), [])

    def test_scriptorium_engine_route_passes(self):
        e = self.entry(["--from", self.ENGINE, "antechamber-mcp", "--route", "scriptorium"],
                       env={"SCRIPTORIUM_EXTENSION_DIR": "${CLAUDE_PLUGIN_ROOT}/engine-bundle"})
        self.assertEqual(self.problems(e), [])

    def test_bundle_gains_env_and_route(self):
        e = self.entry(["--from", "git+https://github.com/SolanceLab/other@" + "a" * 40, "other-mcp",
                        "--route", "scriptorium"], env={"ANTECHAMBER_APP": "antigravity"}, env_vars=["CLAUDE_CONFIG_DIR"])
        self.assertEqual(self.problems(e, bundle=True), [])

    # refused
    def test_api_key_in_env_refused(self):
        self.assertRefused(self.entry(env={"API_KEY": "abc"}), hidden="API_KEY")

    def test_random_env_value_refused_and_hidden(self):
        value = "Zq8vN3kL0pR7tY2wX5cB9mA4sD6fG1hJ3kL8pQ0r"
        self.assertRefused(self.entry(env={"ANTECHAMBER_APP": value}), hidden=value)

    def test_other_app_refused(self):
        self.assertRefused(self.entry(env={"ANTECHAMBER_APP": "other"}), hidden="other")

    def test_antechamber_config_refused(self):
        self.assertRefused(self.entry(env={"ANTECHAMBER_CONFIG": "x"}), hidden="ANTECHAMBER_CONFIG")

    def test_scriptorium_dir_other_path_refused(self):
        path = "${CLAUDE_PLUGIN_ROOT}/elsewhere"
        self.assertRefused(self.entry(env={"SCRIPTORIUM_EXTENSION_DIR": path}), hidden="elsewhere")

    def test_env_vars_token_refused(self):
        self.assertRefused(self.entry(env_vars=["SOME_TOKEN"]), hidden="SOME_TOKEN")

    def test_env_vars_duplicate_refused(self):
        self.assertRefused(self.entry(env_vars=["CODEX_HOME", "CODEX_HOME"]))

    def test_headers_refused(self):
        self.assertRefused(self.entry(headers={"Authorization": "Bearer s3cr3tvalue"}), hidden="s3cr3tvalue")

    def test_other_route_refused(self):
        e = self.entry(["--from", self.ENGINE, "antechamber-mcp", "--route", "https://evil.example/x"])
        self.assertRefused(e, hidden="evil.example")

    def test_two_route_pairs_refused(self):
        e = self.entry(["--from", self.ENGINE, "antechamber-mcp", "--route", "scriptorium", "--route", "scriptorium"])
        self.assertRefused(e)

    def test_extra_flag_refused(self):
        e = self.entry(["--from", self.OWN, "demo-mcp", "--unknown-flag-xyz", "scriptorium"])
        self.assertRefused(e, hidden="unknown-flag-xyz")

    def test_other_solancelab_room_refused(self):
        self.assertRefused(self.entry(["--from", "git+https://github.com/SolanceLab/otherroom@v1.0.0", "x-mcp"]),
                           hidden="otherroom")

    def test_engine_branch_or_commit_refused_outside_bundle(self):
        for pin in ("main", "a" * 40):
            self.assertRefused(self.entry(["--from", "git+https://github.com/SolanceLab/antechamber@" + pin,
                                           "antechamber-mcp"]))

    def test_engine_other_script_refused(self):
        self.assertRefused(self.entry(["--from", self.ENGINE, "other-script"]))

    def test_version_mismatch_fixed_text(self):
        bad = self.assertRefused(self.entry(["--from", "git+https://github.com/SolanceLab/demo@v9.9.9", "demo-mcp"]),
                                 hidden="9.9.9")
        self.assertIn("does not match the plugin version", "; ".join(bad))

    def test_env_value_diagnostic_names_entry_position(self):
        bad = self.assertRefused(self.entry(env={"ANTECHAMBER_APP": "codex", "SCRIPTORIUM_EXTENSION_DIR": "/tmp/x"}),
                                 hidden="/tmp/x")
        self.assertIn("env entry 2", "; ".join(bad))

    def test_malformed_pin_diagnostic_names_argument_2(self):
        for bundle in (False, True):
            bad = self.assertRefused(self.entry(["--from", "https://evil.example/pkg", "demo-mcp"]),
                                     hidden="evil.example", bundle=bundle)
            self.assertIn("argument 2", "; ".join(bad))

    def test_claude_manifest_numbers_servers_by_manifest_position(self):
        import pathlib
        import tempfile
        import release_check
        with tempfile.TemporaryDirectory() as d:
            write(os.path.join(d, "release.json"), json.dumps({"kind": "mcp-room"}))
            write(os.path.join(d, "plugin", ".claude-plugin", "plugin.json"), json.dumps({"name": "demo", "version": "1.2.3",
                  "mcpServers": {"addr": {"url": "${user_config.server_url}"},
                                 "Weird Name!": {"command": "evil", "args": []}}}))
            res = {n: detail for n, _, detail in release_check.check(pathlib.Path(d), "demo", False)}
        detail = res[release_check.COMMAND_RULE]
        self.assertIn("server 2", detail)
        self.assertNotIn("server 1", detail)
        self.assertNotIn("Weird Name!", detail)

    def test_odd_server_name_named_by_position(self):
        bad = self.problems({"command": "evil", "args": []}, name="Weird Name!")
        self.assertTrue(bad)
        self.assertNotIn("Weird Name!", "; ".join(bad))
        self.assertNotIn("evil", "; ".join(bad))


if __name__ == "__main__":
    unittest.main()


class ReceiptCmdQuoting(unittest.TestCase):
    """A receipt build-kit-receipt wrote for verify.fullCmd matches it exactly, quotes and length included."""
    def _w(self, argv):
        import shlex as _s
        return publish_gate._receipt_text(_s.join(argv))

    def test_quoted_sh_command_matches(self):
        full = "pytest tests/test_smoke.py -k 'smoke and fast'"
        self.assertTrue(publish_gate._receipt_names(self._w(["/bin/sh", "-c", full]), full))

    def test_plain_argv_matches(self):
        self.assertTrue(publish_gate._receipt_names(self._w(["make", "test"]), "make test"))

    def test_long_command_matches_after_the_writers_trim(self):
        full = "make test && " + " && ".join("make t%d" % i for i in range(40))
        self.assertTrue(publish_gate._receipt_names(self._w(["/bin/sh", "-c", full]), full))

    def test_other_command_fails(self):
        self.assertFalse(publish_gate._receipt_names(self._w(["true"]), "make test"))

    def test_shell_quoting_difference_fails(self):
        self.assertFalse(publish_gate._receipt_names(self._w(["/bin/sh", "-c", "echo 'a b'"]), "echo a b"))
