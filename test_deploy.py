"""No account, live project, git or network access. Simulates both Windows setups."""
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
HERE=Path(__file__).resolve().parent

class DeployTest(unittest.TestCase):
    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory(prefix="offline-",dir=HERE.parent)
        self.addCleanup(self.tmp.cleanup)
        root=Path(self.tmp.name)
        self.profile=root/"Room profile"
        self.work=root/"Проект разработки"
        self.inst=self.profile/"ProjectStatus"
        self.work.mkdir()
        (self.work/".codex").mkdir()
        (self.profile/"Room").mkdir(parents=True)
        (self.profile/"Room"/"AGENTS.md").write_text("KEEP SETTINGS\n",encoding="utf8")
        (self.profile/"config.toml").write_text('model="unchanged"\n[features]\nshell_tool=false\n[mcp_servers.switchboard]\nurl="http://example.invalid"\n')
        (self.work/"AGENTS.md").write_text("KEEP PROJECT RULES\n",encoding="utf8")
        (self.work/".codex"/"hooks.json").write_text(json.dumps({"hooks":{"StartDemo":[{"demo":True}]}}))
        self.rows=[{"cwd":str(self.work.resolve()),"id":str(uuid.uuid4()),"summary":True,"status":"idle"},
                   {"cwd":str(self.work.resolve()),"id":str(uuid.uuid4()),"status":"active"}]

    def cli(self,file,*args,data=None):
        result=subprocess.run([sys.executable,"-I","-B",str(file),*args],cwd=self.work,timeout=10,
                              env={**os.environ,"PYTHONIOENCODING":"utf8"},input=json.dumps(data).encode() if data else b"",
                              capture_output=True)
        self.assertEqual(result.returncode,0,result.stderr.decode(errors="replace"))
        return result.stdout

    def deploy(self,*extra):
        return self.cli(HERE/"deploy.py","--profile",str(self.profile),"--nick","demo-agent",
                        "--room","#demo","--repository","example/team-docs",*extra)

    def test_fresh_install_can_reapply(self):
        self.deploy("--new")
        self.assertFalse(self.inst.exists())
        self.deploy("--new","--apply","--briefs")
        self.cli(self.inst/"bind.py",data={"threads":self.rows,"observed_at":int(time.time()),"briefs":True})
        self.assertIn(b"Changes: []",self.deploy("--apply"))
        self.assertEqual(len(list((self.inst/"state").glob("t-*.json"))),2)
        self.assertTrue((self.inst/"state"/"briefs.on").exists())
        self.assertIn("KEEP SETTINGS",(self.profile/"Room"/"AGENTS.md").read_text(encoding="utf8"))
        self.assertIn("KEEP PROJECT RULES",(self.work/"AGENTS.md").read_text(encoding="utf8"))
        self.assertIn("StartDemo",json.loads((self.work/".codex"/"hooks.json").read_bytes())["hooks"])
        self.assertEqual(len(list((self.profile/"Backups").glob("*/manifest.json"))),1)
        settings=json.loads((self.inst/"bridge.json").read_bytes())
        self.assertEqual(settings["room"],"#demo")
        self.assertEqual(settings["repository"],"example/team-docs")
        self.assertIn("#demo",(self.inst/"START.txt").read_text("utf8"))
        self.assertIn("example/team-docs",(self.work/"AGENTS.md").read_text("utf8"))
        self.assertIn(b"Changes: []",self.cli(HERE/"deploy.py","--profile",str(self.profile),"--apply"))

    def test_preexisting_instructions_and_room_remain_bound(self):
        policy=self.profile/"Room"/"AGENTS.md"
        policy.write_text("Before\n<!-- ORIGINAL-BRIDGE BEGIN -->\nproject_status project_memory\n<!-- ORIGINAL-BRIDGE END -->\nAfter")
        self.deploy("--new","--apply")
        self.cli(self.inst/"bind.py",data={"threads":self.rows,"observed_at":int(time.time())})
        data=policy.read_text("utf8")
        self.assertTrue(data.startswith("Before") and data.endswith("After"))
        self.assertNotIn("ORIGINAL-BRIDGE",data)
        self.assertIn("#demo",data)
        cfg=(self.inst/"bridge.json").read_bytes()
        for flag,arg in (("--room","#other"),("--repository","another/repo")):
            p=subprocess.run([sys.executable,"-I","-B",str(HERE/"deploy.py"),"--profile",
                              str(self.profile),"--apply",flag,arg],cwd=self.work,capture_output=True,timeout=10)
            self.assertNotEqual(p.returncode,0)
            self.assertEqual((self.inst/"bridge.json").read_bytes(),cfg)

    def test_legacy_update_preserves_owner_and_existing_hooks(self):
        self.inst.mkdir()
        prior={"cwd":str(self.work.resolve()),"scope":"project","labels":{}}
        (self.inst/"owner.json").write_text(json.dumps(prior))
        (self.inst/"state").mkdir()
        (self.inst/"state"/"existing.json").write_text('{"keep": true}')
        with (self.profile/"config.toml").open("a") as out:
            out.write('\n[mcp_servers.project_status]\ncommand="python"\nargs=["room.py"]\nenabled_tools=["project_status"]\ntool_timeout_sec=10\n')
        self.deploy("--apply")
        self.assertIn(b"Changes: []",self.deploy("--apply"))
        self.assertFalse((self.inst/"state"/"briefs.on").exists())
        self.assertEqual(json.loads((self.inst/"owner.json").read_bytes()),prior)
        self.assertEqual(json.loads((self.inst/"state"/"existing.json").read_bytes()),{"keep":True})
        cfg=(self.profile/"config.toml").read_text(encoding="utf8")
        self.assertIn('model="unchanged"',cfg)
        self.assertIn("project_memory",cfg)
        self.assertIn("project_code",cfg)
        self.assertEqual(cfg.count("[mcp_servers.project_status]"),1)
        hooks=json.loads((self.work/".codex"/"hooks.json").read_bytes())["hooks"]
        self.assertEqual([len(hooks[k]) for k in ("UserPromptSubmit","Stop","Interrupt")],[1,1,1])
if __name__=="__main__":unittest.main(verbosity=2)
