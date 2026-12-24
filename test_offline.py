"""离线测试：本机假登录页 + 假网盘，不用账号，不碰真网盘。  python -X utf8 test_offline.py"""
import contextlib, glob, hashlib, http.server, io, json, os, posixpath, shutil, sys, tempfile, threading, unittest
import urllib.parse as up
import baidu_pan as b

FILES, LAZY = {}, [False]
DATA, PARTS, FAULT = {}, {}, {}          # cloud contents; slices on their way; faults to play once or always


def scramble(m):
    """The way Baidu reports an md5: the reverse of plain_md5."""
    m = m[8:16] + m[:8] + m[24:32] + m[16:24]
    m = "".join(format(int(c, 16) ^ (i & 15), "x") for i, c in enumerate(m))
    return m[:9] + chr(ord("g") + int(m[9], 16)) + m[10:]


def fault(k):
    n = FAULT.get(k, 0)
    if n: FAULT[k] = n - 1
    return n > 0


def reset():
    FILES.clear()
    FILES.update({"/a": 1, "/b": 1, "/a/片 1.mp4": 0, "/b/重名.txt": 0, "/a/重名.txt": 0, "/_pcs_.workspace": 1,
                  "/_pcs_.workspace/片 2.mp4": 0, "/many": 1, **{f"/many/{i}": 0 for i in range(1003)}})
    LAZY[0] = False
    for d in (DATA, PARTS, FAULT): d.clear()


class Fake(http.server.BaseHTTPRequestHandler):
    def log_message(self, *a): pass

    def out(self, text, kind="text/html"):
        self.send_response(200); self.send_header("Content-Type", kind); self.end_headers()
        self.wfile.write(text.encode())

    def do_GET(self):
        u = up.urlparse(self.path); q = {k: v[0] for k, v in up.parse_qs(u.query).items()}
        item = lambda p: {"path": p, "server_filename": posixpath.basename(p), "isdir": FILES[p], "size": len(DATA[p][0]) if p in DATA else 5,
                          "md5": DATA[p][1] if p in DATA else "", "fs_id": list(FILES).index(p), "server_mtime": 1700000000}
        if u.path == "/login": self.out('<script>setTimeout(()=>location="/disk/main",800)</script>')
        elif u.path == "/disk/main": self.out("home")
        elif u.path == "/auth": self.out('<script>location="/done#expires_in=2592000&access_token=FAKE.tok-1"</script>')
        elif u.path == "/done": self.out("ok")
        elif q.get("method") == "list":
            s = int(q["start"]); got = [item(p) for p in FILES if p != "/" and posixpath.dirname(p) == q["dir"]]
            if fault("list"): self.out('{"errno": 31034}')
            else: self.out(json.dumps({"errno": 0, "list": got[s:s + 1000]}))
        elif q.get("method") == "uinfo": self.out('{"errno": 0, "vip_type": 0}')
        elif q.get("method") == "filemetas":     # like Baidu: no link for files in the sync space
            i = json.loads(q["fsids"])[0]; sync = list(FILES)[i].startswith("/_pcs_")
            self.out(json.dumps({"errno": 0, "list": [] if sync else [{"dlink": f"{b.API}/dl?id={i}"}]}))
        elif q.get("method") == "download":
            self.send_response(200); self.end_headers(); self.wfile.write(DATA[q["path"]][0])
        elif u.path == "/dl":
            data = DATA[list(FILES)[int(q["id"])]][0]
            if fault("dl"): data = data[:-1]
            if fault("dlbad"): data = b"X" + data[1:]
            self.send_response(200); self.end_headers(); self.wfile.write(data)
        elif q.get("method") == "search":
            root = q["dir"].rstrip("/") + "/"
            self.out(json.dumps({"errno": 0, "has_more": 0, "list": [
                item(p) for p in FILES if p.startswith(root) and q["key"] in posixpath.basename(p)
                and (root != "/" or not p.startswith("/_pcs_"))]}))
        else: self.out('{"errno": -6}')

    def do_POST(self):
        raw = self.rfile.read(int(self.headers["Content-Length"]))
        q = {k: v[0] for k, v in up.parse_qs(up.urlparse(self.path).query).items()}
        if q["method"] == "upload":
            if fault("part"): self.send_response(500); self.end_headers(); return
            data = raw.split(b"\r\n\r\n", 1)[1].rsplit(b"\r\n--", 1)[0]
            PARTS[q["uploadid"], int(q["partseq"])] = data
            return self.out(json.dumps({"md5": hashlib.md5(data).hexdigest()}))
        body = up.parse_qs(raw.decode())
        if q["method"] == "precreate":
            return self.out(json.dumps({"errno": 0, "return_type": 1, "uploadid": body["path"][0]}))
        if q["method"] == "create" and "uploadid" in body:
            p = body["path"][0]
            if fault("lost"): return self.out('{"errno": 0}')
            if p in FILES: return self.out('{"errno": -8}')
            data = b"".join(PARTS[i] for i in sorted(PARTS) if i[0] == p); ms = json.loads(body["block_list"][0])
            if fault("corrupt"): data = data[:-1] + b"?"; ms[-1] = "0" * 32
            DATA[p] = (data, scramble(ms[0] if len(ms) == 1 else hashlib.md5(json.dumps(ms, separators=(",", ":")).encode()).hexdigest()))
            FILES[p] = 0
            while (p := posixpath.dirname(p)) != "/": FILES.setdefault(p, 1)
            return self.out('{"errno": 0}')
        op = up.parse_qs(up.urlparse(self.path).query)["opera"][0]
        for f in json.loads(body["filelist"][0]):
            to = posixpath.join(f.get("dest") or posixpath.dirname(f["path"]), f["newname"])
            if not LAZY[0] and to not in FILES:
                for p in [p for p in FILES if p == f["path"] or p.startswith(f["path"] + "/")]:
                    new = to + p[len(f["path"]):]; FILES[new] = FILES[p]
                    if p in DATA: DATA[new] = DATA[p]
                    if op != "copy": del FILES[p]; DATA.pop(p, None)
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
        b.HOME = tempfile.mkdtemp(); b.STORE = os.path.join(b.HOME, "login.bin"); b.PCS = cls.root; b.WAIT = 0
        os.environ.pop("BAIDU_PAN_BOOK", None)

    def setUp(self):
        reset(); b.API = self.root; b.save_login("FAKE.tok-1", 9999)
        for f in (b.book_path(),):
            if os.path.exists(f): os.remove(f)
        self.d = tempfile.mkdtemp(); self.addCleanup(shutil.rmtree, self.d, True)
        self.src = os.path.join(self.d, "京都 片"); os.makedirs(os.path.join(self.src, "子 文件夹"))
        self.put("短.txt", b"hello"); self.put("子 文件夹/长.mp4", os.urandom(9 << 20)); self.put("desktop.ini", b"x")

    def put(self, name, data):
        with open(os.path.join(self.src, name), "wb") as f: f.write(data)

    def state(self, p="/v/京都 片"): return b.read_book()[p]["状态"]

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

    # ---- upload, check, download
    def test_up_previews_then_sends_and_checks(self):
        self.assertIn("预览", run("up", self.src, "/v")); self.assertEqual(DATA, {})
        r = run("up", self.src, "/v", "--for", "成片", "--text", "无水印", "--go")
        self.assertIn("2 个文件都核对过", r); self.assertEqual(len(DATA), 2)
        self.assertEqual(DATA["/v/京都 片/短.txt"][0], b"hello"); self.assertEqual(self.state(), "核对过")
        self.assertIn("要传 0 个", run("up", self.src, "/v", "--go"))
        self.assertIn("内容核对过", run("check", self.src, "/v/京都 片"))

    def test_up_survives_a_dropped_line_and_busy(self):
        FAULT.update(part=2, list=2); self.assertIn("都核对过", run("up", self.src, "/v", "--go"))

    def test_up_does_not_trust_success(self):
        FAULT["lost"] = 1; self.assertIn("1 个没传上去", run("up", self.src, "/v", "--go")); self.assertEqual(self.state(), "传了一部分")
        self.assertIn("都核对过", run("up", self.src, "/v", "--go")); self.assertEqual(self.state(), "核对过")

    def test_up_notices_damage(self):
        FAULT["corrupt"] = 1; self.assertIn("没传上去", run("up", self.src, "/v", "--go"))

    def test_up_never_overwrites(self):
        run("up", self.src, "/v", "--go"); self.put("短.txt", b"HELLO")
        self.assertIn("内容不同", run("up", self.src, "/v", "--go")); self.assertEqual(DATA["/v/京都 片/短.txt"][0], b"hello")
        self.assertIn("一样的 2 个", run("check", self.src, "/v/京都 片", "--fast"))
        self.assertIn("不一样", run("check", self.src, "/v/京都 片")); self.assertEqual(self.state(), "有差别")

    def test_check_reports_each_kind(self):
        run("up", self.src, "/v", "--go"); self.put("新.txt", b"n"); os.remove(os.path.join(self.src, "短.txt"))
        sys.argv = ["x", "check", self.src, "/v/京都 片", "--json"]; o = io.StringIO()
        with contextlib.redirect_stdout(o), self.assertRaises(SystemExit): b.main()
        r = json.loads(o.getvalue()); self.assertEqual((r["missing"], r["extra"], r["ok"]), (["新.txt"], ["短.txt"], False))
        self.assertIn("是不是该写", run("check", self.src, "/v"))

    def test_many_small_files(self):
        for i in range(60): self.put(f"{i}.txt", str(i).encode())
        self.assertIn("62 个文件都核对过", run("up", self.src, "/v", "--go")); self.assertEqual(DATA["/v/京都 片/59.txt"][0], b"59")

    def test_down_checks_and_never_overwrites(self):
        run("up", self.src, "/v", "--go"); to = os.path.join(self.d, "回来"); os.makedirs(to)
        self.assertIn("预览", run("down", "/v/京都 片", to)); self.assertEqual(os.listdir(to), [])
        FAULT.update(dl=1); run("down", "/v/京都 片", to, "--go")
        for n in ("短.txt", "子 文件夹/长.mp4"):
            with open(os.path.join(self.src, n), "rb") as x, open(os.path.join(to, "京都 片", n), "rb") as y: self.assertEqual(x.read(), y.read())
        with open(os.path.join(to, "京都 片", "短.txt"), "wb") as f: f.write(b"mine!")
        self.assertIn("1 个没动", run("down", "/v/京都 片", to, "--go"))
        with open(os.path.join(to, "京都 片", "短.txt"), "rb") as f: self.assertEqual(f.read(), b"mine!")

    def test_down_from_sync_space(self):
        run("up", self.src, "/_pcs_.workspace", "--go"); to = os.path.join(self.d, "回来"); os.makedirs(to)
        run("down", "/_pcs_.workspace/京都 片", to, "--go")
        for n in ("短.txt", "子 文件夹/长.mp4"):
            with open(os.path.join(self.src, n), "rb") as x, open(os.path.join(to, "京都 片", n), "rb") as y: self.assertEqual(x.read(), y.read())

    def test_down_throws_away_damaged_file(self):
        run("up", os.path.join(self.src, "短.txt"), "/v", "--go"); to = os.path.join(self.d, "回来"); os.makedirs(to)
        FAULT["dlbad"] = 1; self.assertIn("没下载成", run("down", "/v/短.txt", to, "--go")); self.assertEqual(os.listdir(to), [])

    # ---- the list
    def test_list_follows_progress(self):
        run("note", "/v/京都 片", "--for", "成片", "--text", "说明\t带制表符", "--from", self.src); self.assertEqual(self.state(), "没传")
        run("up", os.path.join(self.src, "短.txt"), "/v/京都 片", "--go"); self.assertEqual(self.state(), "传了一部分")
        run("up", self.src, "/v", "--go"); self.assertEqual(self.state(), "核对过")
        self.assertIn("成片", run("files", "/v")); self.assertIn("核对过：1 项", run("list"))
        out = os.path.join(self.d, "表.tsv"); run("files", "/v", "--out", out)
        with open(out, encoding="utf-8-sig") as f: self.assertEqual(len(f.readlines()), 3)
        run("mv", "/v/京都 片", "/b", "--go"); self.assertEqual(self.state("/b/京都 片"), "核对过")
        run("cp", "/a/片 1.mp4", "/b/京都 片", "--go"); FILES["/b/京都 片/多.txt"] = 0
        run("refresh"); self.assertEqual(self.state("/b/京都 片"), "已传没核对")
        for p in [p for p in FILES if p.startswith("/b/京都")]: del FILES[p]
        run("refresh"); self.assertEqual(self.state("/b/京都 片"), "网盘上没有了")

    def test_damaged_list_is_left_alone(self):
        run("note", "/a", "--for", "x")
        with open(b.book_path(), "a", encoding="utf-8") as f: f.write("<<<<<<< HEAD\n")
        self.assertIn("格式不对", run("note", "/b", "--for", "y")); self.assertFalse(os.path.exists(b.book_path() + ".lock"))

    def test_two_writers_lose_nothing(self):
        def w(i):
            with b.Book() as rows: rows[f"/{i}"] = b.new_row(f"/{i}")
        ts = [threading.Thread(target=w, args=(i,)) for i in range(20)]
        [t.start() for t in ts]; [t.join() for t in ts]; self.assertEqual(len(b.read_book()), 20)

    def test_md5_forms(self):
        m = hashlib.md5(b"x").hexdigest(); self.assertEqual(b.plain_md5(scramble(m)), m); self.assertEqual(b.plain_md5(m), m)
        for bad in ("", None, "zz", "z" * 32): self.assertIsNone(b.plain_md5(bad))


if __name__ == "__main__":
    unittest.main()
