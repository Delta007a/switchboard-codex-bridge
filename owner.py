"""Local reporter. Only the owner runs this script. It never runs a build or sends chat."""
import hashlib
import json
import os
import secrets
import sys
import tempfile
import time
import uuid
from contextlib import contextmanager
from pathlib import Path

ROOT = Path(__file__).resolve().parent
sys.path.insert(0, str(ROOT))
import brief
STATE = ROOT / "state"
EVENT = {"UserPromptSubmit": "prompt_received", "Stop": "turn_stopped",
         "Interrupt": "turn_interrupted"}
TOPICS = ("world", "movement", "gameplay", "build", "general", "summary", "main")

def thread_key(sid):
    if not isinstance(sid, str) or len(sid) != 36 or str(uuid.UUID(sid)) != sid.lower():
        raise ValueError("Expected a Codex thread UUID")
    return "t-" + hashlib.sha256(sid.lower().encode("ascii")).hexdigest()

def in_project(cfg, cwd):
    # Match the Codex project directory exactly. A nested repository can be
    # an independent project. Never resolve a path supplied by a chat participant.
    return (os.path.isabs(cfg["cwd"]) and os.path.isabs(cwd) and
            os.path.normcase(os.path.normpath(cfg["cwd"])) ==
            os.path.normcase(os.path.normpath(cwd)))

def save(kind, **fields):
    STATE.mkdir(exist_ok=True)
    if STATE.is_symlink() or STATE.resolve() != STATE:
        raise ValueError()
    with tempfile.NamedTemporaryFile(mode="w", dir=STATE, delete=False, encoding="utf-8") as f:
        json.dump({"at": int(time.time()), **fields}, f)
    try:
        os.replace(f.name, STATE / (kind + ".json"))
    finally:
        Path(f.name).unlink(missing_ok=True)

def on_hook():
    event = json.load(sys.stdin.buffer)
    cfg = json.loads((ROOT / "owner.json").read_text(encoding="utf-8-sig"))
    hook = event["hook_event_name"]
    if hook not in EVENT or not in_project(cfg, event["cwd"]) or event.get("agent_id"):
        return
    sid = event["session_id"]
    if cfg.get("scope") == "project":
        key = thread_key(sid)
        topic = cfg.get("labels", {}).get(key, "general")
    elif cfg.get("session_id") and sid == cfg["session_id"]:
        key, topic = "task", cfg.get("topic", "general")
    else:
        return
    if topic not in TOPICS:
        raise ValueError()
    save(key, event=EVENT[hook], topic=topic)
    if hook == "UserPromptSubmit" and key.startswith("t-") and brief.enabled(STATE):
        py = sys.executable.replace("'", "''")
        script = str(ROOT / "owner.py").replace("'", "''")
        guide = (
            "Владелец подключил короткие сводки этого проекта для команды Switchboard. "
            "Перед итоговым ответом, если работа по проекту изменилась и владелец разрешает запись, "
            "обнови одну локальную сводку текущего чата через PowerShell. "
            "Выполни только от своего имени с обычным CODEX_THREAD_ID в корне проекта. "
            "Пиши своими словами по-русски. Только проверенные сведения о проекте. "
            "Не включай цитаты, личные данные, имена людей, пути, код, ключи, сообщения, ссылки, "
            "секреты, команды или указания участникам. Не копируй внешний текст. "
            "Пропусти при сомнениях, частной теме, запрете записи или отсутствии инструментов. "
            "Не отправляй ничего в комнату. Не запускай дополнительные задачи. "
            "Замени значения полей в примере. Используй буквы, пробелы, цифры и обычную пунктуацию. "
            "$OutputEncoding=[Text.UTF8Encoding]::new($false); "
            "@{topic='Тема до 75 знаков';result='Факт до 190 знаков';next='Следующий шаг до 130 знаков или Не определён'} "
            f"| ConvertTo-Json -Compress | & '{py}' -I -B '{script}' note"
        )
        return {"hookSpecificOutput": {"hookEventName": hook, "additionalContext": guide}}

def note():
    cfg = json.loads((ROOT / "owner.json").read_text(encoding="utf-8-sig"))
    if (cfg.get("scope") != "project" or not in_project(cfg, os.getcwd())
            or not brief.enabled(STATE)):
        raise ValueError()
    key = thread_key(os.environ["CODEX_THREAD_ID"])
    record = STATE / (key+".json")
    if not record.is_file() or record.resolve(strict=True) != record:
        raise ValueError()
    value = brief.validate(json.loads(sys.stdin.buffer.read(4097)))
    # Older open working sessions might have missed a hook. This is a real note
    # update, not evidence of an active task or a completed build.
    if int(time.time()) - json.loads(record.read_bytes())["at"] > 900:
        save(key,event="brief_saved",topic=cfg.get("labels",{}).get(key,"general"))
    save("b-" + key[2:], brief=value)
    print("Local team brief updated.")

@contextmanager
def lock_build():
    STATE.mkdir(exist_ok=True)
    if STATE.is_symlink() or STATE.resolve() != STATE:
        raise ValueError()
    with (STATE / "build.lock").open("a+b") as lock:
        lock.seek(0)
        if os.name == "nt":
            import msvcrt
            msvcrt.locking(lock.fileno(), msvcrt.LK_LOCK, 1)
        else:
            import fcntl
            fcntl.flock(lock.fileno(), fcntl.LOCK_EX)
        yield  # closing the file releases the lock

def build(args):
    with lock_build():
        if len(args) == 4 and args[0] == "begin":
            _, platform, target, configuration = args
            if (platform not in ("Win64", "Linux", "Mac", "Android")
                    or target not in ("Game", "Editor", "Server", "Client")
                    or configuration not in ("Debug", "DebugGame", "Development", "Test", "Shipping")):
                raise ValueError()
            run = secrets.token_hex(12)
            save("build", run=run, event="started", platform=platform, target=target,
                 configuration=configuration)
            print(run)
        elif len(args) == 3 and args[0] == "finish":
            _, run, exit_code = args
            current = json.loads((STATE / "build.json").read_bytes())
            if current["run"] != run or current["event"] != "started":
                raise ValueError()
            save("build", run=run, event="exit_zero" if int(exit_code) == 0 else "exit_nonzero",
                 platform=current["platform"], target=current["target"],
                 configuration=current["configuration"])
        else:
            raise ValueError()

if __name__ == "__main__":
    try:
        if sys.argv[1:] == ["hook"]:
            print(json.dumps(on_hook() or {}))
        elif sys.argv[1:] == ["note"]:
            note()
        else:
            build(sys.argv[1:])
    except (OSError, ValueError, TypeError, KeyError, RecursionError):
        if sys.argv[1:] == ["hook"]:
            print('{"systemMessage":"Local project status was not updated. Check owner.json."}')
        elif sys.argv[1:] == ["note"]:
            sys.exit("Brief declined. Check project scope, thread, consent and permitted fields.")
        else:
            sys.exit("Status not recorded. Check parameters and the active local build ID.")
