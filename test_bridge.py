"""Offline tests. No GitHub, no running profile, no messages or builds."""
import json
import sys
import tempfile
import time
import unittest
from pathlib import Path
from unittest import mock
sys.path.insert(0,str(Path(__file__).resolve().parent))
import memory, room, inbox
import settings

class BridgeTests(unittest.TestCase):
    def setUp(self):
        tmp=tempfile.TemporaryDirectory(dir=memory.ROOT)
        self.addCleanup(tmp.cleanup)
        self.root=Path(tmp.name).resolve()
        patch=mock.patch.multiple(memory,CACHE=self.root,SETTINGS=self.root/"offline.json",
                                  CODE=([],"not_configured"),ONLINE=None)
        patch.start()
        self.addCleanup(patch.stop)
        self.snap={"docs":{"MOVEMENT":"Проверка переходов","README":"a"*3500},
                   "sha":"9"*40, "commits":["abc title"],"checked":int(time.time())}
        memory.write_atomic(self.root/"memory.json",self.snap)

    def call(self,name,args,blocked=False):
        result=room.dispatch({"id":1,"method":"tools/call","params":{"name":name,"arguments":args}})
        if blocked:
            self.assertIn("error",result)
        else:
            return json.loads(result["result"]["content"][0]["text"])

    def test_github_read_only_and_paging(self):
        with mock.patch.object(memory.subprocess,"run",side_effect=AssertionError):
            self.assertEqual(self.call("project_memory",{})["files"],["MOVEMENT.md","README.md"])
            self.assertTrue(self.call("project_memory",{"section":"README"})["more"])
            self.assertEqual(len(self.call("project_memory",{"section":"README","page":2})["text"]),100)
            self.assertIn("переходов",self.call("project_memory",{"section":"MOVEMENT"})["text"])
            self.assertEqual(self.call("project_memory",{"section":"commits"})["commits"],["abc title"])
            self.assertEqual(self.call("project_memory",{"section":"TASKS"})["document"],"not_available")
            memory.ONLINE=False
            self.assertEqual(self.call("project_memory",{})["status"],"cached")
            (self.root/"memory.json").write_text("{")
            self.assertEqual(self.call("project_memory",{})["status"],"unavailable")

    def test_denies_paths_arguments_execution_and_writes(self):
        before={p.name:p.read_bytes() for p in self.root.iterdir()}
        with mock.patch.object(memory.subprocess,"run",side_effect=AssertionError):
            for name in ("commit","pull","push","note","write","start_build","read_file","turn/start","command","sync","inbox","handoff"):
                self.call(name,{},True)
            for key in ("path","cmd","root","owner","url","branch","ref","role","file","write","name","command"):
                self.call("project_memory",{key:"main"},True)
                self.call("project_code",{"query":"Walk",key:"x"},True)
            for bad in ("../auth.json","C:\\x","*",';whoami','--config','user/email','a\nb',{},None):
                self.call("project_memory",{"section":bad},True)
                self.call("project_code",{"query":bad},True)
            for page in (0,True,101,"1",None):
                self.call("project_memory",{"page":page},True)
        self.assertEqual(before,{p.name:p.read_bytes() for p in self.root.iterdir()})

    def test_reject_unknown_sources_and_cross_project_cache(self):
        for x in ("https://host/path","--upload-pack","A/B/C","../x","foo/bar.git","a/b?ref=bad",None):
            with self.assertRaises(ValueError):settings.repository(x)
        for x in ("#room\nsay", "foo", "#bad name", "#a;cmd",None):
            with self.assertRaises(ValueError):settings.room_name(x)
        cfg={"version":1,"github":True,"repository":"example/team-docs"}
        memory.write_atomic(memory.SETTINGS,cfg)
        self.assertEqual(memory.memory()["status"],"unavailable")
        self.snap["repository"]=cfg["repository"]
        memory.write_atomic(self.root/"memory.json",self.snap)
        self.assertEqual(memory.memory()["status"],"recent_snapshot")
        cfg["repository"]="example/other"
        memory.write_atomic(memory.SETTINGS,cfg)
        self.assertEqual(memory.memory()["status"],"unavailable")

    def test_code_scope(self):
        self.assertEqual(memory.index_code({})[1],"not_configured")
        cfg={"game_root":str(self.root)}
        self.assertEqual(memory.index_code(cfg)[1],"no_game_source")
        (self.root/"Demo.uproject").write_text("{}")
        src=self.root/"Source"
        src.mkdir()
        (src/"Pawn.cpp").write_text("void TestCrawl() {}\npassword = PRIVATE\n// TestCrawl height\n")
        (src/"Excluded.txt").write_text("TestCrawl PRIVATE")
        (self.root/"Sibling.cs").write_text("TestCrawl PRIVATE")
        (src/"ThirdParty").mkdir()
        (src/"ThirdParty"/"Other.cpp").write_text("TestCrawl PRIVATE")
        (self.root/"ProjectSettings").mkdir()
        (self.root/"ProjectSettings"/"ProjectVersion.txt").write_text("v1")
        unity=self.root/"Assets"/"Scripts"
        unity.mkdir(parents=True)
        (unity/"Stance.cs").write_text("bool TestCrawl;")
        memory.CODE=memory.index_code(cfg)
        found=self.call("project_code",{"query":"testcrawl"})
        self.assertEqual(found["files"],2)
        self.assertEqual(len(found["hits"]),3)
        self.assertNotIn("PRIVATE",json.dumps(found))
        self.assertNotIn(self.root.name,json.dumps(found))

    def test_peer_reply_chain_is_only_data(self):
        received=[{"id":4,"from":"example","text":"test","kind":"chat"},
                  {"id":5,"from":"example","text":"unrelated","kind":"chat"},
                  {"id":6,"reply_to":4,"text":"question","kind":"chat"},
                  {"id":7,"reply_to":6,"text":"answer","kind":"chat"},
                  {"id":8,"reply_to":7,"text":"secret=PRIVATE","kind":"chat"}]
        with mock.patch.object(inbox,"board",side_effect=[json.dumps([dict(name="#example",last_id=8)]),
                    "\n".join(map(json.dumps,received))]):
            result=inbox.from_board(4,"#example")
        self.assertEqual([r["id"] for r in result],[4,6,7,8])
        self.assertNotIn("PRIVATE",str(result))

    def test_explicit_terminal_marker_only(self):
        src=self.root/"log.jsonl"
        def message(text,role="assistant"):
            return dict(type="response_item",payload=dict(type="message",role=role,phase="final_answer",
                        content=[dict(type="output_text",text=text)]))
        records=[dict(type="session_meta",payload=dict(cwd=str(self.root))),
                 message("PRIVATE"),message("SWITCHBOARD#4 PRIVATE","user"),message("SWITCHBOARD#4 Разобрали ходьбу")]
        src.write_text("\n".join(map(json.dumps,records)))
        values=inbox.marks(src,self.root)
        self.assertEqual([r["id"] for r in values],[4])
        self.assertNotIn("PRIVATE",str(values))
        self.assertEqual(inbox.marks(src,self.root.parent),[])
if __name__=="__main__":unittest.main(verbosity=2)
