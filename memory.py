"""Fixed, owner-configured data sources. No subprocess is launched by an MCP request."""
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import threading
import time
from datetime import datetime, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parent
sys.path.insert(0,str(ROOT))
import settings
CACHE = ROOT / "cache"
SETTINGS = ROOT / "bridge.json"
DOCUMENTS = ("README", "MOVEMENT", "WORLD", "GAME_DESIGN", "DECISIONS", "TASKS",
             "SWITCHBOARD_SUMMARY", "CHANGELOG", "AGENTS")
SECTIONS = ("index", "commits") + DOCUMENTS
WINDOW = 3400
PERIOD = 180
SECRET = re.compile(
    r"(?i)(?:\b(?:authorization|bearer|password|passwd|secret|access.token|api.key|private.key|"
    r"client.secret|пароль|токен)\b\s*[:= ]|(?:gh[pousr]_|github_pat_|sk-(?:proj-)?)[\w-]{8,}|"
    r"-----BEGIN .*KEY|(?:https?|ssh)://\S+@|[\w.+-]+@[\w.-]+\.\w{2,}|"
    r"(?:[a-z]:[\\/]|/home/|/Users/|\\\\[^\\]+\\)|[A-Za-z0-9+/_-]{42,})")
EXT = {".h", ".hpp", ".inl", ".cpp", ".c", ".cs"}
READY = threading.Event()
CODE = ([], "not_configured")
ONLINE = None

def safe_line(line):
    if not line or len(line) > 1700 or SECRET.search(line):
        return "[filtered]" if line else ""
    return "".join(ch for ch in line if ch.isprintable() or ch == "\t")

def utc(stamp):
    return datetime.fromtimestamp(stamp, timezone.utc).isoformat(timespec="seconds")

def config():
    if not SETTINGS.is_file() or SETTINGS.resolve(strict=True) != SETTINGS:
        return {}
    data = json.loads(SETTINGS.read_text("utf-8-sig"))
    if data.get("version") != 1:
        raise ValueError("Unsupported bridge configuration")
    return data

def cache_dir():
    CACHE.mkdir(exist_ok=True)
    if CACHE.resolve(strict=True) != CACHE or CACHE.is_symlink():
        raise ValueError("Linked cache")
    return CACHE

def write_atomic(path, data):
    with tempfile.NamedTemporaryFile(dir=path.parent, delete=False, mode="w", encoding="utf-8") as f:
        json.dump(data, f, ensure_ascii=False)
    try:
        os.replace(f.name, path)
    finally:
        Path(f.name).unlink(missing_ok=True)

def read_cache():
    path = CACHE / "memory.json"
    try:
        if path.resolve(strict=True) != path or path.stat().st_size > 5_000_000:
            return {}
        data=json.loads(path.read_bytes())
        cfg=config()
        if SETTINGS.exists() and (cfg.get("github") is not True or
                data.get("repository")!=settings.repository(cfg.get("repository"))):
            return {}
        return data
    except (OSError, ValueError, RuntimeError, RecursionError):
        return {}

def git(repo, *args):
    # The URL, arguments and cwd come only from trusted installation code.
    exe = shutil.which("git.exe" if os.name == "nt" else "git")
    if not exe:
        raise RuntimeError("Git unavailable")
    env = {k:v for k,v in os.environ.items() if not k.upper().startswith("GIT_")}
    env.update(GIT_TERMINAL_PROMPT="0", GCM_INTERACTIVE="never", GIT_OPTIONAL_LOCKS="0",
               GIT_LFS_SKIP_SMUDGE="1", TMP=str(CACHE), TEMP=str(CACHE))
    cmd = [exe, "--no-pager", "-c", "credential.interactive=false",
           "-c", "core.hooksPath="+str(CACHE/"disabled-hooks"), "-c", "gc.auto=0",
           "-c", "protocol.allow=never", "-c", "protocol.https.allow=always",
           "-c", "http.followRedirects=false", "-c", "fetch.recurseSubmodules=false", *args]
    proc = subprocess.run(cmd, cwd=repo, env=env, stdin=subprocess.DEVNULL,
                          capture_output=True, timeout=24, creationflags=getattr(subprocess,"CREATE_NO_WINDOW",0))
    if proc.returncode:
        raise RuntimeError("Git read failed")
    return proc.stdout.decode("utf-8-sig", "replace")

def sync():
    """Only at local startup, on a fixed timer or during a local owner check."""
    global ONLINE
    cfg=config()
    if cfg.get("github") is not True:
        raise ValueError("No GitHub mirror enabled")
    remote=settings.repository(cfg.get("repository"))
    cache_dir()
    repo = CACHE/"docs.git"
    if repo.resolve() != repo or repo.is_symlink():
        raise ValueError("Unexpected cache path")
    if not (repo/"HEAD").is_file():
        git(CACHE,"init","--bare","--quiet","docs.git")
    git(repo, "fetch","--quiet","--no-tags","--no-recurse-submodules","--no-write-fetch-head",
        "--depth=10", "https://github.com/"+remote+".git", "+refs/heads/main:refs/heads/team-main")
    sha = git(repo,"rev-parse","--verify","refs/heads/team-main^{commit}").strip()
    if not re.fullmatch("[0-9a-f]{40}",sha):
        raise ValueError("Unexpected commit")
    files = {}
    for row in git(repo,"ls-tree","-l",sha).splitlines():
        info, _, name = row.partition("\t")
        if name not in {k+".md" for k in DOCUMENTS}:
            continue
        mode, typ, oid, size = info.split()
        if mode not in ("100644","100755") or typ!="blob" or int(size)>215000:
            continue
        raw = git(repo,"cat-file","blob",oid)
        if "\0" not in raw:
            files[name[:-3]]="\n".join(safe_line(line) for line in raw.splitlines())
    if not files:
        raise ValueError("Empty repository")
    log = git(repo,"log","-8","--no-show-signature","--format=%h %cs %s",sha)
    data = {"sha":sha, "repository":remote, "checked":int(time.time()), "docs":files,
            "commits":[safe_line(line)[:180] for line in log.splitlines()][:8]}
    write_atomic(CACHE/"memory.json",data)
    ONLINE=True
    return data

def memory(section="index", page=1):
    if not isinstance(section,str) or section not in SECTIONS or type(page)!=int or not 1<=page<=100:
        raise ValueError()
    current=read_cache()
    if not current:
        return {"status":"unavailable","branch":"main"}
    age=int(time.time())-current["checked"]
    result={"branch":"main","commit":current["sha"][:12],"checked_utc":utc(current["checked"]),
            "status":"cached" if ONLINE is False or not 0<=age<=PERIOD+60 else "recent_snapshot"}
    if section=="index":
        result["files"]=[key+".md" for key in current["docs"] if key in DOCUMENTS]
        result["latest"]=current["commits"][:1]
    elif section=="commits":
        result["commits"]=current["commits"]
    else:
        doc=current["docs"].get(section)
        if doc is None:
            return {**result,"document":"not_available"}
        start=(page-1)*WINDOW
        result.update(file=section+".md",text=doc[start:start+WINDOW],
                      page=page,more=start+WINDOW<len(doc))
    return result

def index_code(cfg):
    # Only actual Unreal/Unity source trees under the selected game root.
    if not cfg.get("game_root"):
        return [],"not_configured"
    base=Path(cfg["game_root"])
    if not base.is_absolute() or base.resolve(strict=True)!=base or base.parent==base:
        raise ValueError()
    roots=[]
    if any(base.glob("*.uproject")):
        roots.append(base/"Source")
    if (base/"ProjectSettings"/"ProjectVersion.txt").is_file():
        roots.append(base/"Assets"/"Scripts")
    rows=[]
    total=0
    for root in roots:
        if not root.is_dir() or root.resolve()!=root:
            continue
        for folder, dirs, files in os.walk(root,followlinks=False):
            here=Path(folder)
            dirs[:]=sorted(d for d in dirs if not d.startswith(".") and
                          d.lower() not in ("thirdparty","generated","privatekeys","binaries","intermediate","vendor")
                          and (here/d).resolve()==here/d)
            for name in sorted(files):
                path=here/name
                if (path.suffix.lower() not in EXT or path.resolve()!=path or path.is_symlink()
                    or not re.fullmatch(r"[\w. -]{1,96}",name)
                    or re.search(r"(?i)secret|credentials?|password|tokens?|authkey|\.generated\.|\.gen\.",name)):
                    continue
                size=path.stat().st_size
                if size>512000 or path.stat().st_nlink!=1:
                    continue
                if total+size>16_000_000 or len(rows)>=1500:
                    return rows,"partial"
                raw=path.read_bytes()
                if b"\0" in raw: continue
                total+=len(raw)
                rows.append((name,[safe_line(line)[:280] for line in raw.decode("utf-8-sig","replace").splitlines()]))
    return rows,("available" if rows else "no_game_source")

def search_code(query):
    if not isinstance(query,str) or not re.fullmatch(r"[\w][\w .-]{1,62}",query) or len(query.strip())<2 or ".." in query:
        raise ValueError()
    index,status=CODE
    hits=[]
    for name,lines in index:
        for i,line in enumerate(lines):
            if query.casefold() in line.casefold() and line!="[filtered]":
                hits.append(dict(file=name,line=i+1,excerpt="\n".join(lines[max(0,i-1):i+2])[:440]))
                if len(hits)==6:
                    return dict(status=status,files=len(index),hits=hits,limit_reached=True)
    return dict(status=status,files=len(index),hits=hits,limit_reached=False)

def worker():
    global CODE, ONLINE
    while True:
        try:
            cfg=config()
            if cfg.get("github") is True:
                sync()
        except Exception:
            ONLINE=False
        try:
            CODE=index_code(config())
        except Exception:
            CODE=([],"unavailable")
        READY.set()
        time.sleep(PERIOD)

def start():
    if SETTINGS.is_file():
        threading.Thread(target=worker, name="local-memory-refresh",daemon=True).start()

if __name__=="__main__":
    sys.stdout.reconfigure(encoding="utf-8")
    if sys.argv[1:]==["sync"] and config().get("github") is True:
        try:
            sync()
        except Exception:
            sys.exit("GitHub read failed. Check local Git login and access to the team GitHub memory repository/main.")
        print(json.dumps(memory(),ensure_ascii=False))
    elif sys.argv[1:]==["check"]:
        print(json.dumps(memory(),ensure_ascii=False))
    else:
        sys.exit("Expected sync or check.")
