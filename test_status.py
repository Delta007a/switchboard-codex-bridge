"""Offline checks with synthetic data. Run with python -I -B test_status.py."""
import json
import os
import shutil
import subprocess
import sys
import tempfile
import time
import unittest
import uuid
from pathlib import Path

HERE = Path(__file__).resolve().parent

class StatusTests(unittest.TestCase):
    def setUp(self):
        td = tempfile.TemporaryDirectory(prefix="selftest-", dir=HERE)
        self.root = Path(td.name).resolve()
        assert self.root.parent == HERE and self.root.name.startswith("selftest-")
        self.addCleanup(td.cleanup)
        for f in ("room.py", "owner.py", "bind.py", "brief.py","memory.py","inbox.py","settings.py"):
            shutil.copyfile(HERE / f, self.root / f)
        self.config = dict(session_id="test-owner-session", cwd=str(self.root), topic="movement")
        (self.root / "owner.json").write_text(json.dumps(self.config), encoding="utf-8")
        self.canary = "PRIVATE-CONTENT-MUST-NOT-BE-SHARED"

    def run_script(self, name, args, stdin="", ok=True, thread=None):
        env = dict(os.environ)
        if thread is not None:
            env["CODEX_THREAD_ID"] = thread
        result = subprocess.run([sys.executable, "-I", "-B", str(self.root / name), *args],
            input=stdin, encoding="utf-8", capture_output=True, timeout=8, cwd=self.root, env=env)
        self.assertEqual(result.returncode == 0, ok, result.stderr)
        self.assertNotIn(self.canary, result.stdout + result.stderr)
        return result.stdout.strip()

    def hook(self, event, **change):
        payload = dict(self.config, hook_event_name=event, prompt=self.canary,
                       last_assistant_message=self.canary, transcript_path=self.canary)
        payload.update(change)
        self.assertEqual(self.run_script("owner.py", ["hook"], json.dumps(payload)), "{}")

    def exchange(self, *requests):
        lines = [dict(jsonrpc="2.0", id=1, method="initialize",
                      params=dict(protocolVersion="2025-11-25", capabilities={},
                                  clientInfo=dict(name="offline-test",version="1"))),
                 dict(jsonrpc="2.0",method="notifications/initialized")]
        lines.extend(dict(jsonrpc="2.0", id=i, method=m, params=p)
                     for i, (m,p) in enumerate(requests, 2))
        outgoing = "".join(json.dumps(r)+"\n" for r in lines)
        replies = [json.loads(r) for r in self.run_script("room.py", [], outgoing).splitlines()]
        self.assertEqual(len(replies), 1+len(requests))
        self.assertEqual(set(replies[0]["result"]["capabilities"]), {"tools"})
        return replies[1:]

    def read(self):
        result, = self.exchange(("tools/call", {"name":"project_status","arguments":{}}))
        return json.loads(result["result"]["content"][0]["text"])

    def test_read_only_tools(self):
        result, = self.exchange(("tools/list",{}))
        tools = result["result"]["tools"]
        self.assertEqual([t["name"] for t in tools], ["project_status","project_memory","project_code"])
        for tool in tools:
            self.assertTrue(tool["annotations"]["readOnlyHint"])
            self.assertFalse(tool["inputSchema"]["additionalProperties"])
        self.assertEqual(self.read(), {k: {"status": "unknown"} for k in ("task", "build")})

    def test_no_remote_actions_or_paths_even_with_claimed_owner(self):
        self.hook("Stop")
        snapshot = lambda: {p.name:p.read_bytes() for p in (self.root/"state").glob("*")}
        before = snapshot()
        requests = [("tools/call",{"name":n,"arguments":{}}) for n in
                    ("start_build","run","owner","finish","read_file","turn/start")]
        requests.extend([("tools/call",{"name":"project_status","arguments":{k:self.canary}})
                         for k in ("path","command","name","owner","threadId","session_id")])
        requests.extend([("turn/start",{}),("thread/read",{}),("resources/read",{}),
                         ("tools/call",{"name":"project_status","command":"start"})])
        for response in self.exchange(*requests):
            self.assertIn("error", response)
        self.assertEqual(before, snapshot())

    def test_only_selected_thread_and_project(self):
        self.hook("UserPromptSubmit",session_id="other")
        self.hook("Stop",cwd=str(self.root.parent))
        self.assertEqual(self.read()["task"]["status"],"unknown")
        for event, expected in (("UserPromptSubmit","prompt_received"),
                                ("Stop","turn_stopped"),("Interrupt","turn_interrupted")):
            self.hook(event)
            task = self.read()["task"]
            self.assertEqual(task["event"],expected)
            self.assertEqual(task["topic"],"movement")
            raw = (self.root/"state"/"task.json").read_text()
            for item in (self.canary,"test-owner-session","threadId","prompt_text"):
                self.assertNotIn(item, raw)
        self.assertEqual(self.read()["build"]["status"],"unknown")

    def test_build_results_and_out_of_order_finish(self):
        begin = ["begin","Win64","Editor","Development"]
        old = self.run_script("owner.py",begin)
        new = self.run_script("owner.py",begin)
        self.run_script("owner.py",["finish", old, "0"],ok=False)
        self.hook("Stop")
        self.assertEqual(self.read()["build"]["event"],"started")
        self.run_script("owner.py",["finish", new, "20"])
        self.assertEqual(self.read()["build"]["event"],"exit_nonzero")
        self.run_script("owner.py",["finish", new, "0"],ok=False)
        final_id = self.run_script("owner.py",begin)
        self.run_script("owner.py",["finish", final_id, "0"])
        result = self.read()["build"]
        self.assertEqual(result["event"],"exit_zero")
        self.assertNotIn(final_id,json.dumps(result))

    def project_rows(self):
        (self.root / "owner.json").unlink()
        return [dict(id=str(uuid.uuid4()), cwd=str(self.root), summary=True, status="idle"),
                dict(id=str(uuid.uuid4()), cwd=str(self.root), status="active", topic="main"),
                dict(id=str(uuid.uuid4()), cwd=str(self.root.parent), status="active")]

    def bind(self, rows, ok=True, briefs=False):
        info = dict(threads=rows, observed_at=int(time.time()), briefs=briefs)
        self.run_script("bind.py", [], json.dumps(info), ok=ok)

    def test_project_and_new_chat_without_text_or_identity(self):
        rows = self.project_rows()
        self.bind(rows)
        initial = self.read()["project"]
        self.assertEqual(initial["counts"], {"observed_idle":1, "observed_active":1})
        self.assertEqual({e["topic"] for e in initial["recent"]}, {"summary","main"})
        self.hook("Stop", session_id=rows[1]["id"])
        self.hook("UserPromptSubmit", session_id=str(uuid.uuid4()))
        self.hook("Interrupt", session_id=rows[2]["id"], cwd=str(self.root.parent))
        self.hook("Interrupt", session_id=str(uuid.uuid4()), cwd=str(self.root/"nested"))
        self.hook("Interrupt", session_id=rows[0]["id"], agent_id="subagent")
        self.bind(rows)
        result = self.read()
        self.assertEqual(result["project"]["reported_chats"], 3)
        self.assertEqual(result["project"]["counts"], {"observed_idle":1,"turn_stopped":1,"prompt_received":1})
        stored = "".join(p.read_text() for p in (self.root/"state").glob("*.json"))
        for s in [self.canary, str(self.root), self.root.name, *[x["id"] for x in rows]]:
            self.assertNotIn(s, json.dumps(result)+stored)
        self.assertEqual(result["build"],{"status":"unknown"})

    def test_refuse_wrong_project_or_ambiguous_anchor(self):
        rows = self.project_rows()
        self.bind(rows[1:], ok=False)
        rows[2]["summary"] = True
        self.bind(rows, ok=False)
        self.bind(rows[1:], ok=False)
        self.assertFalse((self.root / "owner.json").exists())
        self.assertFalse((self.root / "state").exists())

    def test_all_chats_in_counts_and_bounded_output(self):
        rows = self.project_rows()
        rows.extend(dict(id=str(uuid.uuid4()), cwd=str(self.root), status="idle") for _ in range(25))
        self.bind(rows)
        result = self.read()["project"]
        self.assertEqual(result["reported_chats"], 27)
        self.assertEqual(result["counts"]["observed_idle"], 26)
        self.assertEqual(len(result["recent"]), 12)

    def test_consent_and_brief_only_updates(self):
        rows = self.project_rows()
        self.bind(rows)
        msg = {"topic":"Движение", "result":"Проверена ходьба", "next":"Проверка бега"}
        def note(ok=True, thread=rows[1]["id"], **updates):
            self.run_script("owner.py", ["note"], json.dumps({**msg, **updates}), ok=ok, thread=thread)
        note(False)
        self.bind(rows, briefs=True)
        note(False, rows[2]["id"])
        note(False, command="run")
        for value in ("C:\\Secret", "a@example.org","AK"+"IA"+"12345678901000120", "123456",
                      "https://example.org", "abc.py", "ghp_XXX", "token\nquote", "x"*201,
                      "пароль", "«цитата»", "sk-proj-foo", "api key", self.canary):
            note(False, result=value)
        note()
        note(thread=rows[0]["id"], topic="Итоги")
        self.assertEqual(len(self.read()["project"]["briefs"]), 2)
        self.assertEqual(self.read()["project"]["counts"],{"observed_idle":1,"observed_active":1})
        for rec in self.exchange(("tools/call", {"name":"note","arguments":msg}),
                                 ("tools/call", {"name":"project_status","arguments":msg})):
            self.assertIn("error",rec)
        for f in (self.root/"state").glob("b-*.json"):
            fake = json.loads(f.read_bytes())
            fake["brief"]["result"] = r"C:\Secret"
            f.write_text(json.dumps(fake))
        self.assertEqual(self.read()["project"]["briefs"], [])
        self.bind(rows, briefs=False)
        self.assertNotIn("briefs", self.read()["project"])

    def test_prompt_guidance_without_prompt_copy(self):
        rows = self.project_rows()
        self.bind(rows, briefs=True)
        payload = dict(hook_event_name="UserPromptSubmit", cwd=str(self.root), session_id=str(uuid.uuid4()),
                       prompt=self.canary, transcript_path=self.canary)
        obj = json.loads(self.run_script("owner.py", ["hook"], json.dumps(payload)))
        self.assertIn("owner.py", obj["hookSpecificOutput"]["additionalContext"])
        self.assertEqual(self.read()["project"]["reported_chats"],3)
        for f in (self.root/"state").glob("*.json"):
            self.assertNotIn(self.canary,f.read_text())

    def test_initial_notes_only_for_approved_project_and_never_overwrite(self):
        rows = self.project_rows()
        val = {"topic":"Проект", "result":"Открыта документация", "next":"Планирование"}
        rows[0]["initial_brief"] = val
        rows[2]["initial_brief"] = dict(val, result="Другой проект")
        self.bind(rows)
        self.assertNotIn("briefs", self.read()["project"])
        self.bind(rows, briefs=True)
        rows[0]["initial_brief"] = dict(val, result="Повтор")
        self.bind(rows, briefs=True)
        note, = self.read()["project"]["briefs"]
        self.assertEqual(note["result"], val["result"])

    def test_stale_malformed_and_untrusted_fields(self):
        self.run_script("owner.py",["begin","Win64","Game","Development"])
        path = self.root/"state"/"build.json"
        event = json.loads(path.read_bytes())
        event.update(at=int(time.time())-3600,secret=self.canary)
        path.write_text(json.dumps(event))
        self.assertEqual(self.read()["build"]["status"],"stale")
        event["target"] = self.canary
        path.write_text(json.dumps(event))
        self.assertEqual(self.read()["build"]["status"],"unknown")
        path.write_text("invalid")
        self.assertEqual(self.read()["build"]["status"],"unknown")

if __name__ == "__main__":
    unittest.main(verbosity=2)
