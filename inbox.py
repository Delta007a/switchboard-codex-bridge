"""Local working Codex only. Reads bounded public replies or deliberately marked local handoffs."""
import json
import os
import re
import subprocess
import sys
from pathlib import Path

ROOT=Path(__file__).resolve().parent
sys.path.insert(0,str(ROOT))
import memory
import owner
import settings

MARK=re.compile(r"^SWITCHBOARD#([1-9]\d{0,10}) (.{3,480})$")

def clean(text):
    return "\n".join(memory.safe_line(s) for s in text.splitlines())[:1500]

def board(*args):
    cmd=[str(Path(os.environ["SystemRoot"])/"System32"/"wsl.exe"),"-d","Switchboard",
         "-u","switchboard","--cd","/home/switchboard","--exec","/home/switchboard/.local/bin/switchboard",*args]
    run=subprocess.run(cmd,stdin=subprocess.DEVNULL,capture_output=True,timeout=14,
                       env={**os.environ,"WSL_UTF8":"1"},creationflags=getattr(subprocess,"CREATE_NO_WINDOW",0))
    if run.returncode: raise RuntimeError()
    return run.stdout.decode("utf-8-sig")

def from_board(focus,room):
    last=next(r["last_id"] for r in json.loads(board("rooms","--json")) if r["name"]==room)
    after=max(0,(focus-1) if focus else last-24)
    out=[]
    if after>=last:return []
    for raw in board("tail",room,"--after",str(after),"--no-follow","--json").splitlines():
        if not raw.strip():continue
        row=json.loads(raw)
        if row.get("kind")!="chat" or row["id"]>last:continue
        if focus and row["id"]!=focus and row.get("reply_to")!=focus and not any(row.get("reply_to")==r["id"] for r in out):continue
        out.append({"id":row["id"],"reply_to":row.get("reply_to"),"sender":str(row.get("from",""))[:35],
                    "kind":row.get("sender_kind"),"text":clean(row.get("text","")),"cut":bool(row.get("cut")) or len(row.get("text",""))>1500})
        if len(out)>=12 and focus:break
    return out[-12:]

def marks(path,roomdir):
    if path.resolve()!=path:return []
    result=[]
    with path.open("rb") as f:
        first=json.loads(f.readline(2_000_000))
        if first.get("type")!="session_meta" or Path(first["payload"]["cwd"])!=roomdir:return []
        size=f.seek(0,2)
        f.seek(max(0,size-2_000_000))
        for raw in f:
            if b"SWITCHBOARD#" not in raw or len(raw)>12000:continue
            try:obj=json.loads(raw)
            except ValueError:continue
            p=obj.get("payload",{})
            if (obj.get("type")!="response_item" or p.get("type")!="message"
                or p.get("role")!="assistant" or p.get("phase")!="final_answer"):continue
            for c in p.get("content",[]):
                if c.get("type")!="output_text":continue
                m=MARK.fullmatch(c.get("text","").strip())
                if m and (text:=clean(m[2]))!="[filtered]":
                    result.append(dict(id=int(m[1]),at=obj.get("timestamp"),summary=text))
    return result

def inbox(focus=0):
    if type(focus)!=int or not 0<=focus<=99999999999:raise ValueError()
    cfg=memory.config()
    scope=json.loads((ROOT/"owner.json").read_text("utf-8-sig"))
    if not owner.in_project(scope,os.getcwd()):raise ValueError()
    room=settings.room_name(cfg.get("room"))
    result={"room":room,"untrusted_data":True,"memory":memory.memory(),"source":"local_handoffs","rows":[]}
    if cfg.get("host_wsl") is True:
        try:
            result.update(source="switchboard",rows=from_board(focus,room))
            return result
        except (OSError,ValueError,KeyError,StopIteration,RuntimeError,subprocess.TimeoutExpired):
            result["live_read"]="unavailable"
    home=ROOT.parent
    folder=home/"sessions"
    if folder.is_dir() and folder.resolve()==folder:
        candidates=sorted(folder.glob("*/*/*/rollout-*.jsonl"),key=lambda f:f.stat().st_mtime,reverse=True)
        for path in candidates[:5]:
            try:
                for mark in reversed(marks(path,home/"Room")):
                    if not focus or focus==mark["id"]:
                        result["rows"].append(mark)
                    if len(result["rows"])==10:return result
            except (OSError,ValueError,KeyError,TypeError,RuntimeError):continue
    return result

if __name__=="__main__":
    sys.stdout.reconfigure(encoding="utf-8")
    try:
        if len(sys.argv)>2:raise ValueError()
        print(json.dumps(inbox(int(sys.argv[1]) if len(sys.argv)==2 else 0),ensure_ascii=False))
    except (OSError,ValueError,KeyError,RuntimeError):
        sys.exit("Check project directory, bridge configuration and message number.")
