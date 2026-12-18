"""Owner-only initialization, fed a fresh, minimal list of local Codex thread metadata on stdin."""
import json
import os
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent
sys.path.insert(0, str(ROOT))
from owner import STATE, TOPICS, in_project, save, thread_key
import brief

def bind(data):
    # No titles, previews or conversation data are needed. summary is a boolean
    # set by the local installer when the exact title is «Итоги Switchboard».
    rows = data["threads"]
    anchor, = [x for x in rows if x.get("summary") is True]
    folder = Path(anchor["cwd"])
    if not folder.is_absolute() or not folder.is_dir() or folder.parent == folder:
        raise ValueError("Invalid project")
    if folder.resolve() != Path.cwd().resolve():
        raise ValueError("Run in the project containing the summary chat")
    cfg = {"scope": "project", "cwd": str(folder), "labels": {}}
    target = ROOT / "owner.json"
    if target.is_symlink() or STATE.is_symlink() or STATE.resolve() != STATE:
        raise ValueError("Unexpected link")
    old = None
    if target.exists():
        old = json.loads(target.read_text(encoding="utf-8-sig"))
        if old.get("scope") != "project" or not in_project(old, cfg["cwd"]):
            raise ValueError("Use a fresh installation directory for a different scope")
        cfg["labels"].update(old.get("labels", {}))
    elif STATE.exists() and any(STATE.iterdir()):
        raise ValueError("Unexpected previous state")
    now = int(time.time())
    observed = data["observed_at"]
    if type(observed) is not int or not 0 <= now - observed <= 120:
        raise ValueError("Refresh the local chat list")
    marks, initial = {}, {}
    for row in rows:
        if not in_project(cfg, row["cwd"]):
            continue
        key = thread_key(row["id"])
        topic = "summary" if row is anchor else row.get("topic", "general")
        if key in marks or topic not in TOPICS or (row is not anchor and topic == "summary"):
            raise ValueError("Invalid chat metadata")
        if topic != "general":
            cfg["labels"][key] = topic
        if data.get("briefs") is True and "initial_brief" in row:
            initial["b-"+key[2:]] = brief.validate(row["initial_brief"])
        marks[key] = {"active": "observed_active", "idle": "observed_idle"}.get(
            row.get("status"), "observed_unknown")
    if not target.exists() or old != cfg:
        tmp = ROOT / "owner.json.new"
        with tmp.open("x", encoding="utf-8") as out:
            json.dump(cfg, out, indent=2)
        os.replace(tmp, target)
    added = 0
    for key, event in marks.items():
        if (STATE / (key + ".json")).exists():
            continue
        save(key, event=event, topic=cfg["labels"].get(key, "general"), at=observed)
        added += 1
    flag = STATE / "briefs.on"
    if data.get("briefs") is True and not flag.exists():
        with flag.open("xb"):
            pass
    if data.get("briefs") is False:
        flag.unlink(missing_ok=True)
    if brief.enabled(STATE):
        for key, value in initial.items():
            if not (STATE / (key+".json")).exists():
                save(key, brief=value)
    print(json.dumps({"scope": "project", "matched_chats": len(marks), "added": added,
                      "briefs": flag.is_file()}))

if __name__ == "__main__":
    try:
        bind(json.load(sys.stdin.buffer))
    except (OSError, KeyError, ValueError, TypeError, RuntimeError):
        sys.exit("Check the unique summary chat, project folder, metadata freshness and existing configuration.")
