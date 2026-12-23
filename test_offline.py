"""离线测试：本机假登录页 + 假网盘，不用账号，不碰真网盘。  python -X utf8 test_offline.py"""
import contextlib, glob, http.server, io, json, os, posixpath, sys, tempfile, threading, unittest
import urllib.parse as up
import baidu_pan as b

FILES, LAZY = {}, [False]


def reset():
    FILES.clear()
    FILES.update({"/a": 1, "/b": 1, "/a/片 1.mp4": 0, "/b/重名.txt": 0, "/a/重名.txt": 0, "/_pcs_.workspace": 1,
                  "/_pcs_.workspace/片 2.mp4": 0, "/many": 1, **{f"/many/{i}": 0 for i in range(1003)}})
    LAZY[0] = False


class Fake(http.server.BaseHTTPRequestHandler):
    def log_message(self, *a): pass

    def out(self, text, kind="text/html"):
        self.send_response(200); self.send_header("Content-Type", kind); self.end_headers()
        self.wfile.write(text.encode())

    def do_GET(self):
        u = up.urlparse(self.path); q = {k: v[0] for k, v in up.parse_qs(u.query).items()}
        item = lambda p: {"path": p, "server_filename": posixpath.basename(p), "isdir": FILES[p], "size": 5}
        if u.path == "/login": self.out('<script>setTimeout(()=>location="/disk/main",800)</script>')
        elif u.path == "/disk/main": self.out("home")
        elif u.path == "/auth": self.out('<script>location="/done#expires_in=2592000&access_token=FAKE.tok-1"</script>')
        elif u.path == "/done": self.out("ok")
        elif q.get("method") == "list":
            s = int(q["start"]); got = [item(p) for p in FILES if p != "/" and posixpath.dirname(p) == q["dir"]]
            self.out(json.dumps({"errno": 0, "list": got[s:s + 1000]}))
        elif q.get("method") == "search":
            root = q["dir"].rstrip("/") + "/"
            self.out(json.dumps({"errno": 0, "has_more": 0, "list": [
                item(p) for p in FILES if p.startswith(root) and q["key"] in posixpath.basename(p)
                and (root != "/" or not p.startswith("/_pcs_"))]}))
        else: self.out('{"errno": -6}')

    def do_POST(self):
        body = up.parse_qs(self.rfile.read(int(self.headers["Content-Length"])).decode())
        op = up.parse_qs(up.urlparse(self.path).query)["opera"][0]
        for f in json.loads(body["filelist"][0]):
            to = posixpath.join(f.get("dest") or posixpath.dirname(f["path"]), f["newname"])
            if not LAZY[0] and to not in FILES:
                FILES[to] = FILES[f["path"]]
                if op != "copy": del FILES[f["path"]]
        self.out('{"errno": 0, "info": []}')          # like Baidu: "success" even if it was skipped


def run(*argv):
    sys.argv = ["baidu_pan.py", *argv]; o = io.StringIO()
    try:
        with contextlib.redirect_stdout(o): b.main()
    except SystemExit as e: return str(e)
    return o.getvalue()


class T(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        srv = http.server.ThreadingHTTPServer(("127.0.0.1", 0), Fake)
        srv.handle_error = lambda *a: None            # the browser is closed mid-request
        threading.Thread(target=srv.serve_forever, daemon=True).start()
        cls.root = f"http://127.0.0.1:{srv.server_port}"
        b.HOME = tempfile.mkdtemp(); b.STORE = os.path.join(b.HOME, "login.bin")

    def setUp(self):
        reset(); b.API = self.root; b.save_login("FAKE.tok-1", 9999)

    def test_login_reads_token_and_removes_profile(self):
        look = lambda: set(glob.glob(os.path.join(tempfile.gettempdir(), "baidu_pan_*")))
        before = look()
        with contextlib.redirect_stdout(io.StringIO()):
            got = b.grab(self.root + "/login", self.root + "/auth", self.root + "/done", ("--headless=new",), 40)
        self.assertEqual(got, ("FAKE.tok-1", 2592000)); self.assertEqual(look(), before)

    def test_store_is_encrypted_and_expires(self):
        with open(b.STORE, "rb") as f: self.assertNotIn(b"FAKE", f.read())
        b.save_login("FAKE.tok-1", -1); self.assertIn("到期", run("ls", "/"))

    def test_long_folder(self): self.assertEqual(len(list(b.listing("/many"))), 1003)

    def test_find_covers_sync_space(self):
        r = run("find", "片"); self.assertIn("/a/片 1.mp4", r); self.assertIn("/_pcs_.workspace/片 2.mp4", r)

    def test_preview_changes_nothing(self):
        old = dict(FILES); self.assertIn("预览", run("mv", "/a/片 1.mp4", "/b")); self.assertEqual(FILES, old)

    def test_move_copy_rename(self):
        self.assertIn("做好了", run("mv", "/a/片 1.mp4", "/b", "--go")); self.assertNotIn("/a/片 1.mp4", FILES)
        self.assertIn("做好了", run("cp", "/b/片 1.mp4", "/a", "--name", "新.mp4", "--go")); self.assertIn("/a/新.mp4", FILES)
        self.assertIn("做好了", run("rename", "/a/新.mp4", "旧.mp4", "--go")); self.assertIn("/a/旧.mp4", FILES)

    def test_never_overwrites(self):
        for cmd in ("cp", "mv"):
            self.assertIn("同名", run(cmd, "/a/重名.txt", "/b", "--go")); self.assertIn("/a/重名.txt", FILES)

    def test_does_not_trust_false_success(self):
        LAZY[0] = True; self.assertIn("没看到结果", run("mv", "/a/片 1.mp4", "/b", "--go"))

    def test_bad_input(self):
        self.assertIn("自己里面", run("mv", "/a", "/a/x", "--go")); self.assertIn("不能有 /", run("rename", "/a", "x/y", "--go"))
        self.assertIn("找不到", run("mv", "/a/没有", "/b", "--go"))

    def test_errors_never_show_token(self):
        self.assertNotIn("FAKE", run("status")); b.API = "http://127.0.0.1:9"; r = run("ls", "/")
        self.assertIn("连不上", r); self.assertNotIn("FAKE", r)


if __name__ == "__main__":
    unittest.main()
