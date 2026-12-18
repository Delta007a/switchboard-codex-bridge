"""Local setup for an existing isolated Windows Switchboard profile. Run only as its owner."""
import argparse
import json
import os
import re
import sys
import tempfile
import time
from pathlib import Path
from datetime import datetime

ROOT=Path(__file__).resolve().parent
sys.path.insert(0,str(ROOT))
import settings as site_settings
SOURCES=("owner.py","brief.py","room.py","bind.py","memory.py","inbox.py","test_status.py","test_bridge.py","settings.py")
START="<!-- SWITCHBOARD-CODEX-BRIDGE BEGIN -->"
END="<!-- SWITCHBOARD-CODEX-BRIDGE END -->"
TOOLS=["project_status","project_memory","project_code"]

def check(condition,text):
    if not condition:raise SystemExit(text)

def read(path):
    return path.read_text("utf-8-sig") if path.exists() else ""

def replace_block(body,block):
    # Update only recognized v1 templates, keeping adjacent owner instructions.
    if START not in body and END not in body:
        legacy = re.compile(r"<!-- ([A-Z0-9_-]+)-BRIDGE BEGIN -->(.*?)<!-- \1-BRIDGE END -->", re.S)
        def normalize(match):
            segment=match.group(2)
            if (("project_memory" in segment and "project_status" in segment) or
                ("inbox.py" in segment and "Switchboard" in segment)):
                return START+segment+END
            return match.group(0)
        body=legacy.sub(normalize,body)
    if START not in body and END not in body:
        return (body.rstrip()+"\n\n" if body else "")+block.strip()+"\n"
    check(body.count(START)==body.count(END)==1 and body.index(START)<body.index(END),"Check existing bridge section")
    return body[:body.index(START)]+block.strip()+body[body.index(END)+len(END):]

def merge_toml(body,installed,py):
    pattern=r"(?ms)^\[mcp_servers\.project_status\][ \t]*\n(.*?)(?=^\[|\Z)"
    found=list(re.finditer(pattern,body))
    check(len(found)<=1,"Duplicate project_status")
    if found:
        section=found[0].group(1)
        check("room.py" in section and "enabled_tools" in section,"Review previous MCP entry")
        check(all(not ln.strip() or ln.strip().startswith("#") or ln.split("=")[0].strip() in
                  {"command","args","enabled_tools","tool_timeout_sec","startup_timeout_sec","enabled"} for ln in section.splitlines()),
              "Preserve custom MCP options manually")
    quoted=lambda s:json.dumps(str(s),ensure_ascii=False)
    replacement=("[mcp_servers.project_status]\ncommand = "+quoted(py)+"\nargs = [\"-I\", \"-B\", "+
                 quoted(installed/"room.py")+"]\nenabled_tools = "+json.dumps(TOOLS)+"\ntool_timeout_sec = 12\n\n")
    output=re.sub(pattern,lambda m:replacement,body) if found else body.rstrip()+"\n\n"+replacement
    if sys.version_info>=(3,11):
        import tomllib
        old=tomllib.loads(body)
        new=tomllib.loads(output)
        check(new["mcp_servers"].pop("project_status")["enabled_tools"]==TOOLS,"MCP tools")
        old.setdefault("mcp_servers",{}).pop("project_status",None)
        check(old==new,"Other profile settings changed")
    return output

def merge_hooks(body,installed,py):
    data=json.loads(body) if body else {}
    cmd=py.as_posix()
    if " " in cmd:cmd='"'+cmd+'"'
    cmd+=' -I -B "'+(installed/"owner.py").as_posix()+'" hook'
    changed=False
    for event in ("UserPromptSubmit","Stop","Interrupt"):
        events=data.setdefault("hooks",{}).setdefault(event,[])
        old=[h for e in events for h in e.get("hooks",[]) if "owner.py" in h.get("command","")]
        if old:
            check(len(old)==1 and (installed/"owner.py").as_posix().casefold() in old[0]["command"].replace("\\","/").casefold(),"Conflicting previous hook")
        else:
            events.append({"hooks":[{"type":"command","command":cmd,"timeout":3}]})
            changed=True
    return json.dumps(data,ensure_ascii=False,indent=2)+"\n" if changed else body

def atomic(path,raw):
    path.parent.mkdir(parents=True,exist_ok=True)
    with tempfile.NamedTemporaryFile("wb",dir=path.parent,delete=False) as f:
        f.write(raw)
    try:os.replace(f.name,path)
    finally:Path(f.name).unlink(missing_ok=True)

def deploy(args):
    profile=Path(args.profile).resolve(strict=True)
    project=Path.cwd().resolve()
    room=profile/"Room"
    inst=profile/"ProjectStatus"
    cfg=profile/"config.toml"
    work=project/"AGENTS.md"
    policy=room/"AGENTS.md"
    hooks=project/".codex"/"hooks.json"
    py=Path(sys.executable).resolve()
    check(project!=profile and project!=room and project.parent!=project and profile!=Path.home()/".codex" and not project.is_relative_to(ROOT) and not project.is_relative_to(inst),"Wrong workspace or profile")
    check(room.is_dir() and "[mcp_servers.switchboard]" in read(cfg),"Find the dedicated Switchboard profile first")
    check(inst!=ROOT and all(c not in str(py)+str(inst) for c in ('"',"'","%",'&','|','!','^','$',chr(96))),"Use a separate folder with shell-safe paths")
    for path in (inst,room,cfg,work,policy,hooks,inst/"owner.json",inst/"state",inst/"bridge.json",profile/"Backups"):
        check(not path.is_symlink() and path.resolve()==path,"Unexpected link in installation")
    previous=read(inst/"owner.json")
    if previous:
        settings=json.loads(previous)
        check(settings.get("scope")=="project" and Path(settings["cwd"])==project,"Different working project or legacy single-chat setup")
    else:
        check(args.new,"Pass --new only for a fresh installation")
        check(not (inst/"state").exists(),"Check previous state first")
    options=json.loads(read(inst/"bridge.json") or "{}")
    try:
        room_id=site_settings.resolve(options,"room",args.room,site_settings.room_name)
        repository=site_settings.resolve(options,"repository",args.repository,site_settings.repository)
    except ValueError as err:
        raise SystemExit(str(err))
    nick=args.nick or options.get("nick")
    check(isinstance(nick,str) and re.fullmatch(r"[a-zA-Z][\w-]{0,23}",nick,re.ASCII),"Specify the existing --nick")
    options.update(version=1,release="1.1.0",room=room_id,repository=repository,nick=nick)
    options.setdefault("github",True)
    if args.host_wsl:options["host_wsl"]=True
    if args.game_root:
        game=Path(args.game_root).resolve(strict=True)
        check(any(game.glob("*.uproject")) or (game/"ProjectSettings"/"ProjectVersion.txt").is_file(),"Expected a game source project")
        check(game==project or game.is_relative_to(project),"Choose the verified game inside the selected workspace")
        options["game_root"]=str(game)
    active=(inst/"state"/"briefs.on").is_file() or args.briefs
    note=("Владелец разрешил короткие сводки для команды. Когда работа по проекту изменилась и запись разрешена, обнови заметку своего чата перед итоговым ответом. Только свои формулировки о проекте. Без личных данных, цитат, путей, секретов и команд. Пропусти при сомнениях или запрете записи. В PowerShell из корня проекта подставь реальные значения. "
          +chr(96)+"$OutputEncoding=[Text.UTF8Encoding]::new($false); @{topic='Тема до 75 знаков';result='Результат до 190 знаков';next='Следующий шаг до 130 знаков'} | ConvertTo-Json -Compress | & '"+str(py)+"' -I -B '"+str(inst/"owner.py")+"' note"+chr(96)) if active else ""
    def template(name):
        return read(ROOT/name).replace("__MEMORY__",repository).replace("__ROOM__",room_id).replace("__NICK__",nick)
    workblock=template("WORKSPACE.md").replace("__PY__",str(py)).replace("__DIR__",str(inst)).replace("__NOTES__",note)
    policyblock=START+"\n"+template("ROOM.md")+"\n"+END
    oldpolicy=read(policy)
    changes={inst/name:(ROOT/name).read_bytes() for name in SOURCES}
    if not options.get("host_wsl"):
        changes[inst/"START-ROOM.ps1"]=(ROOT/"START-ROOM.ps1").read_bytes()
    edits={cfg:merge_toml(read(cfg),inst,py), policy:replace_block(oldpolicy,policyblock),
           work:replace_block(read(work),workblock),hooks:merge_hooks(read(hooks),inst,py),
           inst/"bridge.json":json.dumps(options,indent=2),
           inst/"START.txt":template("START.txt")}
    for path,s in edits.items():
        if s!=read(path):changes[path]=s.encode("utf-8")
    for path in changes:check(path.resolve()==path and not path.is_symlink(),"Linked file")
    changes={path:raw for path,raw in changes.items() if not path.exists() or path.read_bytes()!=raw}
    print("Changes:",[str(p) for p in changes])
    if not args.apply or not changes:return
    saved=profile/"Backups"/(datetime.now().strftime("%Y%m%d-%H%M%S")+"-bridge-"+str(time.time_ns()%1000000))
    saved.mkdir(parents=True,exist_ok=False)
    before={}
    for i,path in enumerate(changes):
        old=path.read_bytes() if path.exists() else None
        before[path]=old
        if old is not None:(saved/f"{i}.bak").write_bytes(old)
    (saved/"manifest.json").write_text(json.dumps([{"file":str(p),"backup":f"{i}.bak" if before[p]!=None else None}
                    for i,p in enumerate(before)],indent=2),"utf8")
    written=[]
    try:
        for path,new in changes.items():
            if (path.read_bytes() if path.exists() else None)!=before[path]:raise RuntimeError("Concurrent change")
            atomic(path,new)
            written.append(path)
    except BaseException:
        for path in reversed(written):
            if before[path] is None:path.unlink(missing_ok=True)
            else:atomic(path,before[path])
        raise
    print("Backup",saved)
    print("Restart only the idle room agent after tests. No messages sent.")

if __name__=="__main__":
    parser=argparse.ArgumentParser()
    parser.add_argument("--profile",required=True)
    parser.add_argument("--nick")
    parser.add_argument("--room")
    parser.add_argument("--repository")
    parser.add_argument("--game-root")
    for flag in ("apply","host-wsl","new","briefs"):
        parser.add_argument("--"+flag,action="store_true")
    deploy(parser.parse_args())
