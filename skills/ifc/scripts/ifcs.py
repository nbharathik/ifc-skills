# Fast mode for the `ifc` skill: keeps one IFC model in memory.
# Copy to <project>/.ifc-skills/ifcs.py and run from the project root.
"""python .ifc-skills/ifcs.py open <model.ifc> | exec <script.py> | close"""
import contextlib, hmac, io, json, logging, os, secrets, socket, subprocess, sys, threading, time, traceback
from pathlib import Path
HERE = Path.cwd() / ".ifc-skills"  # the project's scratch folder, wherever this file is
SESSION, LOG, IDLE = HERE / "session.json", HERE / "ifcs.log", 30 * 60

def stamp(path):
    """The state of the file, and of this program: a server that an older version started is not used again."""
    try:
        return [os.stat(path).st_mtime_ns, os.stat(path).st_size, 2]
    except OSError:
        return None

def session():
    try:
        return json.loads(SESSION.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None

def read_line(sock):
    data = b""
    while not data.endswith(b"\n") and (chunk := sock.recv(65536)):
        data += chunk
    return json.loads(data or b"{}")

def request(s, payload, timeout=None):
    try:
        with socket.create_connection(("127.0.0.1", s["port"]), timeout=5) as sock:
            sock.settimeout(timeout)
            sock.sendall((json.dumps({**payload, "token": s["token"]}) + "\n").encode())
            reply = {}
            with contextlib.suppress(ConnectionError):  # on Windows, this is how the end of the other side looks
                reply = dict(read_line(sock))
            return reply or {"ok": False, "error": "Python ended without a message (as with exit code 139)"}
    except (OSError, TypeError, KeyError, ValueError):
        return {"ok": False, "error": "the fast mode server is not reachable"}

def ping(s):
    """Whether the server is there. If it is busy with another script, this waits until that has ended."""
    return bool(s) and request(s, {"op": "ping"}).get("ok") is True

def logged(start=0):
    with contextlib.suppress(OSError):
        return LOG.read_bytes()[start:]
    return b""

def forget():
    with contextlib.suppress(OSError):  # Windows: a reader may hold it for a moment
        SESSION.unlink(missing_ok=True)

class Watch:
    """Takes the place of IfcOpenShell's change log and only remembers that something was changed."""
    changed = False

    def __getattr__(self, name):
        def note(*args, **kwargs):
            self.changed = True
        return note

def end_with(client, done):
    """End this server if the command that waits for the answer was stopped. Its script would go on for ever."""
    with contextlib.suppress(OSError):
        client.recv(1)
    if not done.is_set():
        os._exit(1)

def serve(path):
    import ifcopenshell
    before, start = stamp(path), time.time()
    base = {"model": ifcopenshell.open(path), "IFC_PATH": path}
    lost = [line for line in ifcopenshell.get_log().splitlines()
            if "not found" in line or "Overwriting" in line or "Token '" in line]
    if lost:
        sys.exit(f"{path} has lines that IfcOpenShell cannot read, so elements may be missing: {lost[0][:200]}")
    base["LOAD_SECONDS"] = round(time.time() - start, 2)
    server, token = socket.create_server(("127.0.0.1", 0)), secrets.token_urlsafe(24)
    server.settimeout(IDLE)
    draft = SESSION.with_suffix(".tmp")
    draft.unlink(missing_ok=True)
    draft.touch(mode=0o600, exist_ok=False)  # whoever can read the token can run code as this user
    draft.write_text(json.dumps({
        "path": path, "stamp": before, "port": server.getsockname()[1], "pid": os.getpid(),
        "token": token, "load_seconds": base["LOAD_SECONDS"]}), encoding="utf-8")
    for _ in range(100):  # Windows refuses to replace a file while someone reads it
        with contextlib.suppress(PermissionError):
            os.replace(draft, SESSION)
            break
        time.sleep(0.05)
    while True:
        try:
            conn, _ = server.accept()
        except socket.timeout:
            break
        with conn:
            conn.settimeout(2)
            try:
                req, reply = dict(read_line(conn)), {"ok": True}
            except (OSError, TypeError, ValueError):  # some other program
                continue
            conn.settimeout(None)
            if not hmac.compare_digest(str(req.get("token")).encode(), token.encode()):
                reply = {"ok": False, "error": "unauthorized"}
            elif req.get("op") == "exec":
                out, watch, done, script, start = io.StringIO(), Watch(), threading.Event(), req["name"], len(logged())
                scope = {**base, "__name__": "__main__", "__file__": script}
                base["model"].transaction = watch
                threading.Thread(target=end_with, args=(conn, done), daemon=True).start()
                os.chdir(HERE.parent)  # the last script may have gone elsewhere
                sys.path[0] = os.path.dirname(script)
                try:
                    with contextlib.redirect_stdout(out), contextlib.redirect_stderr(out):
                        exec(compile(req["code"], script, "exec"), scope)
                except BaseException as error:
                    if not isinstance(error, SystemExit) or error.code:
                        reply.update(ok=False, traceback=traceback.format_exc())
                # As when Python ends: files that the script left open are written, and its logging is over.
                for name, module in list(sys.modules.items()):  # a helper file may be corrected before the next script
                    file = str(getattr(module, "__file__", ""))
                    if name != "__main__" and file.startswith(str(HERE)) and "site-packages" not in file:
                        vars(sys.modules.pop(name)).clear()
                scope.clear()
                logging.root.handlers.clear()
                logging.root.setLevel(logging.WARNING)
                # What other programs print that the script has started goes to the log.
                reply["output"] = out.getvalue() + logged(start).decode("utf-8", "replace")
                done.set()
                # Memory must hold what the file holds. After a script that changed the model this
                # server ends, saved or not, and the next command reads the file again.
                if watch.changed or base["model"].transaction is not watch:
                    reply["changed"] = True
                    server.close()
            with contextlib.suppress(OSError):
                conn.sendall((json.dumps(reply, default=str) + "\n").encode())
            if reply.get("changed") or req.get("op") == "stop" and reply["ok"]:
                break

def open_model(path):
    path = os.path.abspath(path)
    if not os.path.isfile(path):
        return {"ok": False, "error": f"no such file: {path}"}
    with open(path, "rb") as f:
        f.seek(max(0, os.path.getsize(path) - 100_000))
        if path.lower().endswith(".ifc") and b"END-ISO-10303-21" not in f.read():
            return {"ok": False, "error": f"{path} was cut off: it does not end with END-ISO-10303-21. "
                                          "Get a complete copy."}
    s = session()
    live = ping(s)
    if live and s["path"] == path and s["stamp"] == stamp(path):
        return {"ok": True, "reused": True, "path": path, "load_seconds": s["load_seconds"]}
    changed = bool(s) and s["path"] == path and s["stamp"] != stamp(path)
    if live:
        request(s, {"op": "stop"}, 10)
    forget()
    old = session()  # Windows: perhaps it is still there
    HERE.mkdir(exist_ok=True)
    if not (HERE / ".gitignore").exists():
        (HERE / ".gitignore").write_text("*\n", encoding="utf-8")
    # On Windows with a hidden console. Without one, each program that a script starts would open a window of its own.
    detach = ({"creationflags": subprocess.CREATE_NO_WINDOW | subprocess.CREATE_NEW_PROCESS_GROUP}
              if os.name == "nt" else {"start_new_session": True})
    LOG.write_bytes(b"")
    with open(LOG, "a", encoding="utf-8") as log:  # a program that an earlier script started may still write to it
        proc = subprocess.Popen([sys.executable, __file__, "serve", path],
                                stdin=subprocess.DEVNULL, stdout=log, stderr=log, **detach)
    while (s := session()) in (None, old):
        if proc.poll() is not None:
            return {"ok": False, "error": f"could not open the model (exit code {proc.returncode})",
                    "log": LOG.read_text(encoding="utf-8", errors="replace")[-2000:]}
        time.sleep(0.2)
    if s["pid"] != proc.pid:  # another command opened a model at the same time
        proc.terminate()
        if s["path"] != path:
            return {"ok": False, "error": f"{s['path']} was opened at the same time, and a project holds one model"}
    report = {"ok": True, "reused": False, "path": path, "load_seconds": s["load_seconds"]}
    return {**report, "reloaded": True, "reason": "the file changed on disk"} if changed else report

def run(script):
    s = session()
    if s and (not ping(s) or s["stamp"] != stamp(s["path"])):  # idle and gone, or changed, perhaps during the wait
        print(json.dumps(report := open_model(s["path"])), file=sys.stderr)
        s = session() if report["ok"] else None
    reply = {"ok": False, "error": "no model is open", "fix": "python .ifc-skills/ifcs.py open <model.ifc>"}
    if s:
        code = Path(script).read_text(encoding="utf-8-sig")
        reply = request(s, {"op": "exec", "code": code, "name": os.path.abspath(script)})
    sys.stdout.write(reply.pop("output", ""))
    if reply.pop("changed", False) and s["stamp"] == stamp(s["path"]):
        reply["unsaved"] = (f"The script changed the model in memory and did not save it to {s['path']}. "
                            "The next command reads that file again, without the change.")
        if reply["ok"]:
            print(json.dumps({"ok": True, "unsaved": reply["unsaved"]}), file=sys.stderr)
    if not reply["ok"]:
        print(json.dumps(reply), file=sys.stderr)
    return 0 if reply["ok"] else 1

def main():
    for stream in (sys.stdout, sys.stderr):
        stream.reconfigure(encoding="utf-8", errors="replace")
    command, arg = (sys.argv[1:] + ["", ""])[:2]
    if len(sys.argv) > 3:
        report = {"ok": False, "error": "only one file: a script gets the model that is open, and no arguments"}
    elif command in ("serve", "exec"):
        return serve(arg) or 0 if command == "serve" else run(arg)
    elif command == "open":
        report = open_model(arg)
    elif command == "close":
        s = session()
        report = {"ok": True, "closed": (s or {}).get("path"), "stopped": request(s, {"op": "stop"}, 10)["ok"]}
        forget()
    else:
        report = {"ok": False, "error": __doc__}
    print(json.dumps(report))
    return 0 if report["ok"] else 1

if __name__ == "__main__":
    sys.exit(main())
