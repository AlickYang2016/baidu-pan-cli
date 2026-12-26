#!/usr/bin/env python3
"""百度网盘命令行。只连百度官方接口，只用 Python 自带的库，扫码登录，没有删除功能。

登录    login（弹出浏览器窗口，手机扫码） · status（还剩几天、用了多少） · logout
看      ls /路径 [--dirs] · tree /路径 [--depth 2] · find 关键词 [--dir /路径]
整理    mkdir /路径 · mv /原路径 /目标文件夹 [--name 新名字] · cp（同 mv） · rename /原路径 新名字
传      up 本地文件或文件夹 /网盘文件夹      传完自动核对；已经有的跳过，同名不同内容的停下
        down /网盘路径 本地文件夹            下载完自动核对
        check 本地路径 /网盘路径 [--fast]    比较两边内容，不下载；--fast 只比名字和大小
清单    note /网盘路径 --for 用途 --text 说明 [--from 本地路径]   记一笔（还没传的也能先记）
        list [/网盘路径] [--state 没传]      清单和进度
        refresh [/网盘路径]                  到网盘上看一遍，更新清单里的大小和状态
        files /网盘路径 [--out 表.tsv]       逐个文件：名字、大小、日期、用途、说明、状态
        book [清单文件.tsv]                  看或改清单存在哪

例：python -X utf8 baidu_pan.py up "D:/成片/京都.mp4" "/我的视频/日本" --for 成片 --text "无水印母版" --go

mv / cp / rename / up / down 不加 --go 只预览。碰到同名就停下，不覆盖。
ls / find / list / files / check / up / down 可加 --json。没全部成功时退出码不是 0。
「同步」里的文件夹在 /_pcs_.workspace/ 下。在 Git Bash 里用要先 export MSYS_NO_PATHCONV=1。
安全：不经手密码。令牌用 Windows 账户加密（DPAPI）存在 ~/.baidu_pan/，每台电脑各扫一次码，约 30 天到期。
随时可在 https://passport.baidu.com/v6/appAuthority 解除授权（应用名 mcp_server）。
"""
import argparse, csv, ctypes, hashlib, json, os, posixpath, shutil, stat, subprocess, sys, tempfile, time, uuid
import http.client, urllib.error, urllib.parse, urllib.request
from concurrent.futures import ThreadPoolExecutor
from ctypes import wintypes

HOME = os.path.join(os.path.expanduser("~"), ".baidu_pan")
STORE = os.path.join(HOME, "login.bin")
API = "https://pan.baidu.com"
PCS = "https://d.pcs.baidu.com"    # file contents go through this one
SYNC = "/_pcs_.workspace"    # what the client shows as 「同步」
# client_id published by Baidu in https://github.com/baidu-netdisk/mcp for personal users
AUTH = ("https://openapi.baidu.com/oauth/2.0/authorize?response_type=token"
        "&client_id=QHOuRXiepJBMjtk0esLhrPoNlQyYd0mF&redirect_uri=oob&scope=basic,netdisk")
WAIT = 3
SIGNIN = "https://pan.baidu.com/login"
DONE = "https://openapi.baidu.com/oauth/2.0/login_success"


class PanError(Exception):
    code = 0


class Busy(PanError):
    """Worth another try: the network failed or Baidu asked to slow down."""


class _Blob(ctypes.Structure):
    _fields_ = [("n", wintypes.DWORD), ("p", ctypes.POINTER(ctypes.c_char))]


def _dpapi(data, protect):
    buf = ctypes.create_string_buffer(data, len(data))
    src, dst = _Blob(len(data), buf), _Blob()
    fn = ctypes.windll.crypt32.CryptProtectData if protect else ctypes.windll.crypt32.CryptUnprotectData
    if not fn(ctypes.byref(src), None, None, None, None, 1, ctypes.byref(dst)):
        raise PanError("登录信息加密/解密失败，请重新 login")
    try:
        return ctypes.string_at(dst.p, dst.n)
    finally:
        free = ctypes.windll.kernel32.LocalFree
        free.argtypes = [ctypes.c_void_p]
        free(ctypes.cast(dst.p, ctypes.c_void_p))


def save_login(token, seconds):
    os.makedirs(HOME, exist_ok=True)
    tmp = STORE + ".tmp"
    with open(tmp, "wb") as f:
        f.write(_dpapi(json.dumps({"t": token, "until": time.time() + seconds}).encode(), True))
    os.replace(tmp, STORE)


def load_login():
    if not os.path.exists(STORE):
        raise PanError("还没登录，先运行 login 扫码")
    with open(STORE, "rb") as f:
        d = json.loads(_dpapi(f.read(), False))
    if d["until"] < time.time():
        raise PanError("登录到期了，再运行一次 login 扫码")
    return d


# ---------- requests ----------
ERR = {-6: "登录失效，重新 login", 111: "登录失效，重新 login", 20017: "登录失效，重新 login",
       -7: "名字不合法或没有权限", -8: "目标位置已有同名文件", -9: "找不到这个文件或文件夹",
       -10: "网盘空间不够", 6: "百度不允许这个应用访问", 12: "这一批里有文件没成功",
       31034: "请求太频繁，等一会儿再试", 31064: "这个应用没有权限动这里", 42211: "查询失败，请重试"}


def call(path, query, body=None):
    q = dict(query, access_token=load_login()["t"])
    data = urllib.parse.urlencode(body).encode() if body is not None else None
    req = urllib.request.Request(API + path + "?" + urllib.parse.urlencode(q), data=data,
                                 headers={"User-Agent": "pan.baidu.com"})
    try:
        with urllib.request.urlopen(req, timeout=40) as r:
            out = json.loads(r.read().decode("utf-8"))
    except urllib.error.HTTPError as e:      # never show the URL: it carries the token
        try:
            out = json.loads(e.read().decode("utf-8"))
            out.setdefault("errno", out.get("error_code", e.code))
        except Exception:
            raise Busy(f"百度返回 HTTP {e.code}") from None
    except Exception as e:
        raise Busy(f"连不上百度（{type(e).__name__}）") from None
    n = out.get("errno", 0)
    if n:
        detail = sorted({i.get("errno") for i in out.get("info") or [] if isinstance(i, dict) and i.get("errno")})
        err = (Busy if n in (31034, 42211, -1) else PanError)(
            "；".join(ERR.get(c, "百度报错") + f"（{c}）" for c in ([n] + detail)))
        err.code = n
        raise err
    return out


def steady(fn, *args):
    """For steps that are safe to repeat."""
    for t in range(6):
        try:
            return fn(*args)
        except Busy:
            if t == 5:
                raise
            time.sleep(WAIT * (t + 1))


def norm(p):
    if not p.startswith("/"):
        raise PanError(f"路径要以 / 开头：{p}（在 Git Bash 里用要先设 MSYS_NO_PATHCONV=1）")
    return posixpath.normpath("/" + p.strip("/"))


def listing(d):
    start = 0
    while True:
        got = call("/rest/2.0/xpan/file", {"method": "list", "dir": norm(d), "order": "name",
                                           "start": start, "limit": 1000})["list"]
        yield from got
        if len(got) < 1000:
            return
        start += 1000


def size(n):
    for u in ("B", "KB", "MB", "GB", "TB"):
        if n < 1024 or u == "TB":
            return f"{n:.0f} {u}" if u == "B" else f"{n:.1f} {u}"
        n /= 1024


def line(f):
    return f"{'[文件夹]' if f['isdir'] else size(f['size']):>10}  "


# ---------- login ----------
def browser():
    for base in ("ProgramFiles", "ProgramFiles(x86)", "LOCALAPPDATA"):
        for tail in (r"Google\Chrome\Application\chrome.exe", r"Microsoft\Edge\Application\msedge.exe"):
            p = os.path.join(os.environ.get(base, ""), tail)
            if os.path.isfile(p):
                return p
    raise PanError("没找到 Chrome 或 Edge")


def grab(signin=SIGNIN, auth=AUTH, done=DONE, extra=(), wait=300):
    """Open a throw-away browser profile, wait for the official result page, return (token, seconds)."""
    prof = tempfile.mkdtemp(prefix="baidu_pan_")
    local = urllib.request.build_opener(urllib.request.ProxyHandler({}))
    proc = subprocess.Popen([browser(), f"--user-data-dir={prof}", "--remote-debugging-port=0", "--no-first-run",
                             "--no-default-browser-check", "--disable-extensions", "--disable-sync", "--disable-background-mode",
                             "--window-size=1100,800", *extra, signin],
                            stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    base, asked, end = None, False, time.time() + wait
    try:
        while time.time() < end:
            time.sleep(1)
            if proc.poll() is not None:
                raise PanError("窗口被关掉了，没有登录成功")
            try:
                if base is None:
                    with open(os.path.join(prof, "DevToolsActivePort")) as f:
                        base = "http://127.0.0.1:" + f.readline().strip()
                pages = [t for t in json.loads(local.open(base + "/json/list", timeout=5).read()) if t["type"] == "page"]
            except (OSError, ValueError):
                continue
            for t in pages:
                u = t["url"]
                if u.startswith(done) and "#" in u:
                    d = urllib.parse.parse_qs(u.split("#", 1)[1])
                    if "access_token" in d:
                        return d["access_token"][0], int(d.get("expires_in", ["2592000"])[0])
                if not asked and u.startswith(signin.rsplit("/", 1)[0] + "/disk"):
                    local.open(urllib.request.Request(base + "/json/new?" + urllib.parse.quote(auth, safe=""), method="PUT"), timeout=5)
                    asked = True
                    print("扫码成功。在新打开的页面上点「授权」。", flush=True)
        raise PanError("5 分钟内没完成登录，窗口已关，重新运行 login 即可")
    finally:
        if proc.poll() is None:
            subprocess.run(["taskkill", "/PID", str(proc.pid), "/T", "/F"], capture_output=True)
            try:
                proc.wait(timeout=15)
            except subprocess.TimeoutExpired:
                # The browser we started still holds files in this temporary profile.
                proc.kill()
                proc.wait(timeout=15)
        # Browser workers can still hold profile files after the parent has
        # exited. Back off while waiting rather than thrashing a busy disk.
        deadline = time.monotonic() + 180
        delay = 0.25
        while True:
            shutil.rmtree(long(prof), ignore_errors=True)
            if not os.path.exists(prof):
                break
            if time.monotonic() >= deadline:
                print(f"!! 临时浏览器资料夹没删干净，请手动删：{prof}")
                break
            time.sleep(delay)
            delay = min(delay * 2, 3.0)


# ---------- commands ----------
def cmd_login(a):
    print("正在打开百度网盘登录页：点「去登录」，用手机百度网盘 App 扫码。", flush=True)
    save_login(*grab())
    print("登录好了。")
    cmd_status(a)


def cmd_logout(a):
    if os.path.exists(STORE):
        os.remove(STORE)
    print("本机的登录已删除。要连授权一起取消：https://passport.baidu.com/v6/appAuthority")


def cmd_status(a):
    days = (load_login()["until"] - time.time()) / 86400
    q = call("/api/quota", {})
    print(f"已登录，还有 {days:.0f} 天到期。网盘用了 {size(q['used'])} / {size(q['total'])}")


def cmd_ls(a):
    if a.json:
        return show([brief(f) for f in listing(a.path) if f["isdir"] or not a.dirs])
    n = 0
    for f in listing(a.path):
        if f["isdir"] or not a.dirs:
            print(line(f) + f["server_filename"])
            n += 1
    print(f"共 {n} 个")


def cmd_tree(a):
    def walk(d, depth):
        for f in listing(d):
            print("  " * (a.depth - depth) + line(f).strip() + "  " + f["server_filename"])
            if f["isdir"] and depth > 1:
                walk(f["path"], depth - 1)
    walk(a.path, a.depth)


def cmd_find(a):
    # Baidu's search from "/" leaves out the sync space, so search it as well
    n, rows = 0, []
    for root in ([norm(a.dir)] if a.dir else ["/", SYNC]):
        page = 0
        while True:
            page += 1
            r = call("/rest/2.0/xpan/file", {"method": "search", "key": a.key, "dir": root, "recursion": 1,
                                             "page": page, "num": 500})
            for f in r["list"]:
                if root == "/" and not a.dir and f["path"].startswith(SYNC + "/"):
                    continue
                rows.append(brief(f))
                if not a.json:
                    print(line(f) + f["path"])
                n += 1
            if not r.get("has_more") or not r["list"]:
                break
    if a.json:
        return show(rows)
    print(f"找到 {n} 个")


def cmd_mkdir(a):
    print("建好了：" + call("/rest/2.0/xpan/file", {"method": "create"},
                          {"path": norm(a.path), "isdir": 1, "size": 0, "rtype": 0})["path"])


def names(folder):
    return {f["server_filename"] for f in listing(folder)}


def manage(op, item, src, dst, name, go, text):
    # Baidu answers "success" even when it skipped a file because of a name clash,
    # so look before and after instead of trusting the answer.
    if posixpath.basename(src) not in names(posixpath.dirname(src)):
        raise PanError(f"找不到 {src}")
    if name in names(dst):
        raise PanError(f"{posixpath.join(dst, name)} 已经有同名的了，没有动")
    if op != "copy":                         # a list that cannot follow has to stop us before the drive changes
        row_moves(read_book(), src, posixpath.join(dst, name))
    if not go:
        print("预览（没有执行，加 --go 才动）：" + text)
        return
    call("/rest/2.0/xpan/file", {"method": "filemanager", "opera": op},
         {"async": 0, "ondup": "fail", "filelist": json.dumps([item], ensure_ascii=False)})
    for _ in range(5):
        if name in names(dst) and (op == "copy" or posixpath.basename(src) not in names(posixpath.dirname(src))):
            if op != "copy":
                try:
                    move_rows(src, posixpath.join(dst, name))
                except PanError as e:
                    raise PanError(f"网盘上已经做好了（{text}），但清单没跟着改：{e}") from None
            print("做好了：" + text)
            return
        time.sleep(1)
    raise PanError("百度说成功了，但没看到结果，请到网盘里看一眼：" + text)


def cmd_mv(a, op="move"):
    src, dst = norm(a.src), norm(a.dst)
    name = a.name or posixpath.basename(src)
    if "/" in name:
        raise PanError("新名字里不能有 /")
    if src == "/" or dst == src or dst.startswith(src + "/"):
        raise PanError("不能把文件夹放进它自己里面")
    manage(op, {"path": src, "dest": dst, "newname": name, "ondup": "fail"}, src, dst, name, a.go,
           f"{'移动' if op == 'move' else '复制'} {src} → {posixpath.join(dst, name)}")


def cmd_cp(a):
    cmd_mv(a, "copy")


def cmd_rename(a):
    src = norm(a.src)
    if src == "/" or "/" in a.name:
        raise PanError("新名字里不能有 /")
    manage("rename", {"path": src, "newname": a.name}, src, posixpath.dirname(src), a.name, a.go,
           f"改名 {src} → {a.name}")


# ---------- comparing contents without downloading ----------
MB = 1 << 20
SLICES = (4, 16, 32)          # MB; which one was used depends on the member level of whoever uploaded


def plain_md5(m):
    """Baidu scrambles the md5 it reports: undo that. None if it is in a form not seen before."""
    m = (m or "").lower()
    if len(m) != 32:
        return None
    try:
        if m[9] >= "g":
            m = m[:9] + format(ord(m[9]) - ord("g"), "x") + m[10:]
            m = "".join(format(int(c, 16) ^ (i & 15), "x") for i, c in enumerate(m))
            m = m[8:16] + m[:8] + m[24:32] + m[16:24]
        return m if len(m) == 32 and int(m, 16) >= 0 else None
    except ValueError:
        return None


def digests(path):
    """Read a file once. Returns {0: whole md5, 4: [md5 of each 4 MB], 16: [...], 32: [...]}"""
    whole, run, out = hashlib.md5(), {s: hashlib.md5() for s in SLICES}, {s: [] for s in SLICES}
    before = os.stat(path)
    with open(path, "rb") as f, ThreadPoolExecutor(4) as ex:
        n = 0
        while True:
            d = f.read(4 * MB)
            if not d:
                break
            list(ex.map(lambda h: h.update(d), [whole, *run.values()]))
            n += len(d)
            for s in SLICES:
                if n % (s * MB) == 0:
                    out[s].append(run[s].hexdigest())
                    run[s] = hashlib.md5()
    for s in SLICES:
        if n % (s * MB) or n == 0:
            out[s].append(run[s].hexdigest())
    after = os.stat(path)
    if (before.st_size, before.st_mtime_ns) != (after.st_size, after.st_mtime_ns) or n != after.st_size:
        raise PanError("读的时候文件正在变，等它写完再来")
    out[0] = whole.hexdigest()
    return out


def same(d, cloud_md5):
    """A file sent in several slices gets the md5 of its list of slice md5s, not of its contents."""
    ok = {d[0]}
    for s in SLICES:
        for sep in ((",", ":"), (", ", ": ")):
            ok.add(hashlib.md5(json.dumps(d[s], separators=sep).encode()).hexdigest())
    return plain_md5(cloud_md5) in ok


def long(p):
    p = os.path.abspath(p)
    return p if os.name != "nt" or p.startswith("\\\\") else "\\\\?\\" + p


JUNK = {"desktop.ini", "thumbs.db", ".ds_store"}


def local_files(top):
    """({relative path: size}, [things left out]) ; a single file has the relative path ''."""
    if not os.path.exists(top):
        raise PanError(f"这台电脑上没有 {top}（本地路径写成 D:/文件夹 这样）")
    if os.path.isfile(top):
        return {"": os.path.getsize(top)}, []
    out, left, todo = {}, [], [""]
    while todo:
        rel = todo.pop()
        try:
            entries = list(os.scandir(long(os.path.join(top, rel))))
        except OSError as e:
            raise PanError(f"读不了 {os.path.join(top, rel)}（{type(e).__name__}）") from None
        for e in entries:
            r = f"{rel}/{e.name}" if rel else e.name
            st = e.stat(follow_symlinks=False)
            if stat.S_ISLNK(st.st_mode) or getattr(st, "st_reparse_tag", 0) == 0xA0000003:
                left.append(r + "（指向别处的链接）")
            elif e.is_dir():
                todo.append(r)
            elif e.name.lower() not in JUNK:
                out[r] = st.st_size
    return out, left


def cloud_item(path):
    path = norm(path)
    if path == "/":
        return {"path": "/", "isdir": 1, "size": 0}
    try:
        for f in steady(lambda: list(listing(posixpath.dirname(path)))):
            if f["server_filename"] == posixpath.basename(path):
                return f
    except PanError as e:
        if e.code != -9:
            raise
    return None


def cloud_files(item):
    """{relative path: file}. Goes folder by folder: Baidu's own recursive list can skip some. Any failure stops it."""
    if item is None:
        return {}
    if not item["isdir"]:
        return {"": item}
    out, todo, cut = {}, [item["path"]], len(item["path"].rstrip("/")) + 1
    with ThreadPoolExecutor(3) as ex:
        while todo:
            found = [f for got in ex.map(lambda d: steady(lambda: list(listing(d))), todo) for f in got]
            todo = [f["path"] for f in found if f["isdir"]]
            out.update((f["path"][cut:], f) for f in found if not f["isdir"])
    return out


def compare(local, path, fast=False, say=lambda *_: None):
    """Compare a file with a file, or a folder with a folder."""
    mine, left = local_files(local)
    item = cloud_item(path)
    if item and bool(item["isdir"]) != os.path.isdir(local):
        raise PanError("一边是文件，一边是文件夹，没法比")
    theirs = cloud_files(item)
    r = {"same": [], "missing": [], "different": [], "extra": sorted(set(theirs) - set(mine)), "left_out": left}
    for i, (rel, n) in enumerate(sorted(mine.items()), 1):
        f = theirs.get(rel)
        if f is None:
            r["missing"].append(rel)
        elif f["size"] != n:
            r["different"].append(rel)
        elif fast:
            r["same"].append(rel)
        else:
            say(f"  核对 {i}/{len(mine)}  {rel or posixpath.basename(path)}")
            r["same" if same(digests(long(os.path.join(local, rel) if rel else local)), f.get("md5")) else "different"].append(rel)
    return r, mine, theirs


# ---------- upload / download ----------
def slice_mb():
    return {1: 16, 2: 32}.get(steady(call, "/rest/2.0/xpan/nas", {"method": "uinfo"}).get("vip_type"), 4)


def send_part(path, upload, n, data):
    edge = uuid.uuid4().hex
    body = (f'--{edge}\r\nContent-Disposition: form-data; name="file"; filename="f"\r\n'
            "Content-Type: application/octet-stream\r\n\r\n").encode() + data + f"\r\n--{edge}--\r\n".encode()
    q = {"method": "upload", "type": "tmpfile", "path": path, "uploadid": upload, "partseq": n, "access_token": load_login()["t"]}
    req = urllib.request.Request(PCS + "/rest/2.0/pcs/superfile2?" + urllib.parse.urlencode(q), data=body, headers={
        "User-Agent": "pan.baidu.com", "Content-Type": "multipart/form-data; boundary=" + edge})
    try:
        with urllib.request.urlopen(req, timeout=300) as r:
            got = json.loads(r.read()).get("md5")
    except Exception as e:                   # never show the URL: it carries the token
        raise Busy(f"第 {n + 1} 片没传上去（{type(e).__name__}）") from None
    if got != hashlib.md5(data).hexdigest():
        raise Busy(f"第 {n + 1} 片传过去内容不对")


def send(local, path, mb):
    """Upload one file to a path that is free. Returns its digests; the caller looks at what arrived."""
    d = digests(local)
    n = os.path.getsize(local)
    body = {"path": path, "size": n, "isdir": 0, "rtype": 0, "block_list": json.dumps(d[mb])}
    r = steady(call, "/rest/2.0/xpan/file", {"method": "precreate"}, dict(body, autoinit=1))
    if r.get("return_type") != 2:            # 2: Baidu already had the contents
        with open(local, "rb") as f, ThreadPoolExecutor(3) as ex:
            jobs = []
            for i in range(len(d[mb])):
                jobs.append(ex.submit(steady, send_part, path, r["uploadid"], i, f.read(mb * MB)))
                if len(jobs) > 3:            # keep only a few slices in memory
                    jobs.pop(0).result()
            for j in jobs:
                j.result()
        try:
            call("/rest/2.0/xpan/file", {"method": "create"}, dict(body, uploadid=r["uploadid"]))
        except Busy:
            pass                             # it may have worked: the caller looks
    return d


def fetch(f, target):
    meta = steady(call, "/rest/2.0/xpan/multimedia", {"method": "filemetas", "dlink": 1, "fsids": json.dumps([f["fs_id"]])})
    # a name of its own: "x.part" may be somebody's file, here or in the same download
    part = None

    def once():
        token = {"access_token": load_login()["t"]}
        if meta.get("list"):
            url = meta["list"][0]["dlink"] + "&" + urllib.parse.urlencode(token)
        else:                                # the sync space gets no link: ask for the file by its path
            url = PCS + "/rest/2.0/pcs/file?" + urllib.parse.urlencode({"method": "download", "path": f["path"], **token})
        try:
            with urllib.request.urlopen(urllib.request.Request(url, headers={"User-Agent": "pan.baidu.com"}), timeout=60) as r, open(part, "wb") as o:
                shutil.copyfileobj(r, o, 4 * MB)
        except (urllib.error.URLError, http.client.HTTPException) as e:
            raise Busy(f"下载断了（{getattr(e, 'code', type(e).__name__)}）") from None
        except (OSError, EOFError) as e:
            raise PanError(f"写不进去或断了（{type(e).__name__}）") from None
        if os.path.getsize(part) != f["size"]:
            raise Busy("没下完整")
    os.makedirs(os.path.dirname(target), exist_ok=True)
    try:
        fd, part = tempfile.mkstemp(prefix=".baidu_pan_", suffix=".part", dir=os.path.dirname(target))
        os.close(fd)
        steady(once)
        if not same(digests(part), f.get("md5")):
            raise PanError("下载下来核对不上，没有留下")
        if os.path.exists(target):
            raise PanError("本地已有同名文件，没有动")
        os.rename(part, target)
    finally:
        if part and os.path.exists(part):
            os.remove(part)


def run_jobs(jobs, work, a, verb):
    """jobs: [(name, size, args)]. Small files go four at a time. One failure does not stop the others."""
    bad, done, count = {}, {}, [0]

    def one(job):
        name, n, args = job
        t = time.time()
        try:
            done[name] = work(*args)
            text = f"{verb}  {size(n)}  {time.time() - t:.0f} 秒  {name}"
        except (PanError, OSError) as e:
            bad[name] = str(e) if isinstance(e, PanError) else type(e).__name__
            text = f"!! 没成功  {name}：{bad[name]}"
        count[0] += 1
        if not a.json:
            print(f"  {count[0]}/{len(jobs)}  {text}\n", end="", flush=True)
    with ThreadPoolExecutor(4) as ex:
        list(ex.map(one, [j for j in jobs if j[1] <= 4 * MB]))
    for j in jobs:
        if j[1] > 4 * MB:
            one(j)
    return bad, done


def show(x):
    print(json.dumps(x, ensure_ascii=False, indent=1))


def brief(f):
    return {"path": f["path"], "dir": bool(f["isdir"]), "size": f["size"], "changed": day(f.get("server_mtime"))}


def day(t):
    return time.strftime("%Y-%m-%d", time.localtime(t)) if t else ""


def some(title, names, base=""):
    if names:
        print(f"{title} {len(names)} 个")
        for x in list(names)[:20]:
            print("    " + (x or base))
        if len(names) > 20:
            print(f"    ……还有 {len(names) - 20} 个（加 --json 看全部）")


def cmd_up(a):
    src = os.path.abspath(a.src)
    path = posixpath.join(norm(a.dst), os.path.basename(src))
    if not os.path.basename(src):
        raise PanError("不能传整个盘，选一个文件夹")
    if a.go:                                 # find out now, not after everything has been sent
        listable(path)
        read_book()
    # sizes first; contents of what is already there are checked below, only with --go
    r, mine, theirs = compare(src, path, fast=not a.go, say=(lambda *_: None) if a.json else lambda t: print(t, flush=True))
    total = sum(mine[x] for x in r["missing"])
    if not a.json:
        print(f"{'' if a.go else '预览（没有执行，加 --go 才传）：'}{src} → {path}")
        print(f"要传 {len(r['missing'])} 个，{size(total)}；网盘上已经有 {len(r['same'])} 个" + ("" if a.go else "（只比了大小）"))
        some("!! 网盘上有同名的，但内容不同，不会覆盖：", r["different"], path)
        some("跳过：", r["left_out"])
        if path.startswith(SYNC + "/"):
            print("注意：这里是「同步」，开着同步的电脑都会自动下载一份。")
    bad = {}
    if a.go:
        mb = slice_mb() if r["missing"] else 4
        at = lambda x: (long(os.path.join(src, x) if x else src), posixpath.join(path, x) if x else path, mb)
        bad, sent = run_jobs([(x or os.path.basename(src), mine[x], at(x)) for x in r["missing"]], send, a, "传上去了")
        for t in range(4):                   # look at what really arrived; a new file can take a moment to show up
            theirs = cloud_files(cloud_item(path))
            wrong = [x for x in sent if not ((f := theirs.get("" if not os.path.isdir(src) else x)) and same(sent[x], f.get("md5")))]
            if not wrong:
                break
            time.sleep(WAIT)
        for x in wrong:
            bad[x] = "传完再看，网盘上没有，或者和本地的核对不上。别删本地的"
            if not a.json:
                print(f"  !! {x}：{bad[x]}")
        done = not bad and not r["different"]
        log_upload(path, src, a, mine, theirs, done)
    if a.json:
        show({"cloud": path, "done": bool(a.go), "to_send": [] if a.go else r["missing"], "bytes": total, "failed": bad,
              "already_there": len(r["same"]), "different": r["different"], "left_out": r["left_out"]})
    if bad or (a.go and r["different"]):
        raise PanError(f"{len(bad)} 个没传上去，{len(r['different'])} 个同名但内容不同。再运行一次同样的命令，只会补没传的")
    if a.go and not a.json:
        print(f"全部在网盘上了，{len(mine)} 个文件都核对过。")


DEVICES = {"CON", "PRN", "AUX", "NUL", "CONIN$", "CONOUT$", *(d + n for d in ("COM", "LPT") for n in "123456789¹²³")}
NOT_IN_NAMES = set('<>:"/\\|?*') | {chr(i) for i in range(32)}


def fits(name):
    """Can Windows hold this file or folder name? "nul" and "nul.txt" mean a device there, not a file."""
    return bool(name) and not (set(name) & NOT_IN_NAMES or name != name.rstrip(". ") or name.split(".")[0].rstrip(" ").upper() in DEVICES
                or len(name.encode("utf-16-le", "surrogatepass")) > 255 * 2)


def cmd_down(a):
    item = cloud_item(a.src)
    if not item or item["path"] == "/":
        raise PanError(f"网盘上没有 {a.src}" if not item else "不能下载整个网盘，选一个文件夹")
    if not os.path.isdir(a.dst):
        raise PanError(f"这台电脑上没有文件夹 {a.dst}")
    top = os.path.join(os.path.abspath(a.dst), posixpath.basename(item["path"]))
    theirs, jobs, there, odd = cloud_files(item), [], [], []
    for rel, f in sorted(theirs.items()):
        # only the names made here count, not those of the cloud folders above
        if not all(fits(p) for p in [posixpath.basename(item["path"]), *(rel.split("/") if rel else [])]):
            odd.append(rel or f["path"])
            continue
        t = long(os.path.join(top, *rel.split("/")) if rel else top)
        if os.path.exists(t):
            ok = os.path.isfile(t) and os.path.getsize(t) == f["size"] and (not a.go or same(digests(t), f.get("md5")))
            (there if ok else odd).append(rel or f["path"])
        else:
            jobs.append((rel or posixpath.basename(f["path"]), f["size"], (f, t)))
    total = sum(j[1] for j in jobs)
    free = shutil.disk_usage(a.dst).free
    if not a.json:
        print(f"{'' if a.go else '预览（没有执行，加 --go 才下载）：'}{item['path']} → {top}")
        print(f"要下载 {len(jobs)} 个，{size(total)}；这个盘还剩 {size(free)}；已经有 {len(there)} 个")
        some("!! 本地有同名但内容不同的，或名字 Windows 存不了，不会动：", odd)
    if total + 1024 * MB > free:
        raise PanError("这个盘放不下（要多留 1 GB）")
    bad = run_jobs(jobs, fetch, a, "下载并核对好了")[0] if a.go else {}
    if a.json:
        show({"local": top, "done": bool(a.go), "to_fetch": [] if a.go else [j[0] for j in jobs], "bytes": total,
              "failed": bad, "already_there": len(there), "different": odd})
    if bad or (a.go and odd):
        raise PanError(f"{len(bad)} 个没下载成，{len(odd)} 个没动。再运行一次同样的命令，只会补缺的")


def cmd_check(a):
    path = norm(a.path)
    r, mine, theirs = compare(a.local, path, a.fast, (lambda *_: None) if a.json else lambda t: print(t, flush=True))
    ok = not r["missing"] and not r["different"] and bool(mine)
    if not a.fast:
        log_check(path, a.local, mine, ok, r)
    if a.json:
        show(dict(r, ok=ok, contents_compared=not a.fast))
    else:
        print(f"一样的 {len(r['same'])} 个" + ("（只比了名字和大小，没比内容）" if a.fast else "（内容核对过）"))
        some("!! 网盘上没有：", r["missing"], path)
        some("!! 大小或内容不一样：", r["different"], path)
        some("网盘上多出来的（不算出错）：", r["extra"], path)
        some("没比（跳过）：", r["left_out"])
    if not ok:
        hint = posixpath.join(path, os.path.basename(os.path.abspath(a.local)))
        raise PanError("本地是空的" if not mine else "两边不一样" + (
            f"。是不是该写 {hint}？" if len(r["missing"]) == len(mine) and posixpath.basename(path) != posixpath.basename(hint) else ""))


# ---------- the list: what each thing is, and how far it got ----------
COLS = ["网盘位置", "用途", "说明", "状态", "网盘大小", "网盘文件数", "本地大小", "本地文件数", "本地位置", "核对日期"]
STATES = ["没传", "传了一部分", "已传没核对", "核对过", "有差别", "网盘上没有了"]
KINDS = {"视频": "mp4 mov mkv avi m4v webm lrf mts", "图片": "jpg jpeg png heic gif webp dng raw psd tif tiff bmp",
         "声音": "mp3 wav m4a flac aac ogg", "字幕": "srt ass vtt", "文档": "doc docx pdf ppt pptx xls xlsx txt md tsv csv epub",
         "压缩包": "zip rar 7z tar gz", "程序": "exe msi apk dmg iso", "代码": "py js ts html css json ps1 sh"}
KIND = {e: k for k, v in KINDS.items() for e in v.split()}


def book_path():
    p = os.environ.get("BAIDU_PAN_BOOK")
    link = os.path.join(HOME, "book.txt")
    if not p and os.path.exists(link):
        with open(link, encoding="utf-8") as f:
            p = f.read().strip()
    p = p or os.path.join(HOME, "清单.tsv")
    if not os.path.splitdrive(p)[0] and os.name == "nt":
        raise PanError(f"清单的位置要写全，像 D:/清单.tsv 这样：{p}")
    return p


def path_fault(paths):
    """What is wrong with these values for the first column, or "". It is the key, so it is never cleaned up silently."""
    seen = set()
    for p in paths:
        why = ("是空的" if not p.strip() else "里有换行、制表符这类控制符" if set(p) & set("\t\r\n\0") else
               "要以 / 开头" if not p.startswith("/") else "重复了" if p in seen else "")
        if why:
            return f"网盘位置{why}：{p!r}"
        seen.add(p)
    return ""


def listable(path):
    fault = path_fault([path])
    if fault:
        raise PanError(f"没法记进清单，{fault}")


def read_book():
    p = book_path()
    if not os.path.exists(p):
        return {}
    try:
        with open(p, encoding="utf-8-sig", newline="") as f:
            rows = list(csv.reader(f, delimiter="\t", quoting=csv.QUOTE_NONE))
    except OSError as e:
        raise PanError(f"读不了清单（{type(e).__name__}）：{p}") from None
    except (UnicodeError, csv.Error):        # saved by another program in another encoding
        raise PanError(f"清单格式不对（不是 UTF-8 的制表符表格），先修好：{p}") from None
    if not rows or rows[0] != COLS or any(len(r) != len(COLS) for r in rows if r):
        raise PanError(f"清单格式不对（可能有合并冲突或少了一列），先修好：{p}")
    fault = path_fault(r[0] for r in rows[1:] if r)
    if fault:                                # going on would drop a row at the next save
        raise PanError(f"清单格式不对（{fault}），先修好：{p}")
    return {r[0]: dict(zip(COLS, r)) for r in rows[1:] if r}


class Book:
    """with Book() as rows: change rows. Two programs on one computer take turns."""
    def __enter__(self):
        self.p = book_path()
        os.makedirs(os.path.dirname(os.path.abspath(self.p)), exist_ok=True)
        end = time.time() + 20
        while True:
            try:
                os.close(os.open(self.p + ".lock", os.O_CREAT | os.O_EXCL))
                break
            except (FileExistsError, PermissionError):
                if time.time() > end:
                    raise PanError(f"清单正被别的程序占着；确定没有的话删掉 {self.p}.lock") from None
                time.sleep(0.1)
        try:
            self.rows = read_book()
        except BaseException:
            os.remove(self.p + ".lock")
            raise
        return self.rows

    def __exit__(self, kind, *_):
        try:
            if kind is None:
                self.save()
        finally:
            os.remove(self.p + ".lock")

    def save(self):
        """All or nothing: whatever goes wrong, the old list stays and no half-written file is left."""
        table, tmp = [[str(r[c]) for c in COLS] for _, r in sorted(self.rows.items())], self.p + f".{uuid.uuid4().hex}.tmp"
        fault = path_fault(r[0] for r in table)
        if fault:
            raise PanError(f"清单没写，原来的没动，{fault}")
        owned = False
        try:
            with open(tmp, "x", encoding="utf-8-sig", newline="") as f:
                owned = True
                for r in [COLS] + table:
                    f.write("\t".join(" ".join(x.split()) if i else x for i, x in enumerate(r)) + "\n")
            os.replace(tmp, self.p)
        except BaseException as e:
            try:
                if owned:
                    os.remove(tmp)
            except OSError:
                pass
            if isinstance(e, (OSError, UnicodeError)):
                raise PanError(f"清单没写进去，原来的没动（{type(e).__name__}）：{self.p}") from None
            raise


def under(p, top):
    return p == top or top == "/" or p.startswith(top + "/")


def cover(rows, path):
    """The row for this path or for the nearest folder above it."""
    while path not in rows and path != "/":
        path = posixpath.dirname(path)
    return rows.get(path)


def fill(row, **new):
    names = {"use": "用途", "text": "说明", "state": "状态", "cn": "网盘大小", "cf": "网盘文件数", "ln": "本地大小",
             "lf": "本地文件数", "local": "本地位置", "day": "核对日期"}
    row.update({names[k]: v for k, v in new.items() if v is not None})


def new_row(path):
    return dict(dict.fromkeys(COLS, ""), 网盘位置=path)


def here(p):
    return os.environ.get("COMPUTERNAME", "?") + " " + os.path.abspath(p)


def log_upload(path, src, a, mine, theirs, done):
    with Book() as rows:
        up = cover(rows, path)
        if up and up["网盘位置"] != path and not (a.use or a.text):
            if up["状态"] == "没传":             # part of something already listed: keep one row for it
                fill(up, state="传了一部分")
            return
        fill(rows.setdefault(path, new_row(path)), use=a.use, text=a.text, state="核对过" if done else "传了一部分",
             cn=sum(f["size"] for f in theirs.values()), cf=len(theirs), ln=sum(mine.values()), lf=len(mine),
             local=here(src), day=day(time.time()) if done else None)


def log_check(path, local, mine, ok, r):
    with Book() as rows:
        if path in rows and mine:            # an empty local folder says nothing about the drive
            fill(rows[path], state="核对过" if ok else "没传" if len(r["missing"]) == len(mine) else
                 "有差别" if r["different"] else "传了一部分", day=day(time.time()), local=here(local),
                 ln=sum(mine.values()), lf=len(mine))


def row_moves(rows, src, dst):
    """{old path: new path} of the rows that go along. Stops if one would replace a row that is already there."""
    to = {p: dst + p[len(src):] for p in rows if under(p, src)}
    for new in to.values():
        listable(new)
        if new in rows and new not in to:
            raise PanError(f"清单里已经有一行 {new}，搬过去会盖掉它；先在清单里改好这一行")
    return to


def move_rows(src, dst):
    if not os.path.exists(book_path()):
        return
    with Book() as rows:
        gone = {new: rows.pop(old) for old, new in row_moves(rows, src, dst).items()}
        for new, row in gone.items():
            row["网盘位置"] = new
        rows.update(gone)


def look(row):
    """Update one row from what is on the drive now."""
    theirs = cloud_files(cloud_item(row["网盘位置"]))
    n, c = str(sum(f["size"] for f in theirs.values())), str(len(theirs))
    changed, state = (n, c) != (row["网盘大小"], row["网盘文件数"]), row["状态"]
    if not theirs:
        state = "没传" if state in ("", "没传") else "网盘上没有了"
    elif row["本地文件数"] and (int(c) < int(row["本地文件数"]) or int(n) < int(row["本地大小"])):
        state = "传了一部分"
    elif state in ("", "没传", "网盘上没有了", "传了一部分") or (changed and state == "核对过"):
        state = "已传没核对"
    fill(row, state=state, cn=n, cf=c)


def cmd_note(a):
    path = norm(a.path)
    listable(path)
    with Book() as rows:
        row = dict(rows.get(path) or new_row(path))
    fill(row, use=a.use, text=a.text)
    if a.local:
        mine, _ = local_files(a.local)
        fill(row, local=here(a.local), ln=sum(mine.values()), lf=len(mine))
    look(row)
    with Book() as rows:
        rows[path] = row
    print_rows([row])


def print_rows(rows):
    for r in rows:
        n = r["网盘大小"] if r["网盘文件数"] not in ("", "0") else r["本地大小"]
        print(f"[{r['状态']}] {size(int(n)) if n not in ('', '0') else '大小没记':>9}  {r['网盘位置']}")
        about = "：".join(x for x in (r["用途"], r["说明"]) if x)
        if about:
            print("      " + about)


def cmd_list(a):
    rows = [r for r in read_book().values() if under(r["网盘位置"], norm(a.path)) and a.state in (None, r["状态"])]
    if a.json:
        return show(rows)
    print_rows(rows)
    print("—" * 20)
    for s in STATES:
        got = [r for r in rows if r["状态"] == s]
        if got:
            print(f"{s}：{len(got)} 项")
    print(f"共 {len(rows)} 项。清单在 {book_path()}；状态是上次记下的，要最新的先运行 refresh")


def cmd_refresh(a):
    top = norm(a.path)
    todo = {p: dict(r) for p, r in read_book().items() if under(p, top)}
    for p, r in todo.items():
        old = r["状态"]
        look(r)
        if r["状态"] != old:
            print(f"{p}：{old or '（空）'} → {r['状态']}")
    with Book() as rows:
        for p, r in todo.items():
            if p in rows:
                fill(rows[p], state=r["状态"], cn=r["网盘大小"], cf=r["网盘文件数"])
    print(f"看过 {len(todo)} 项")


def cmd_files(a):
    if a.out and (os.path.normcase(os.path.realpath(a.out)) == os.path.normcase(os.path.realpath(book_path()))
                  or (os.path.exists(a.out) and os.path.exists(book_path()) and os.path.samefile(a.out, book_path()))):
        raise PanError("--out 写的就是清单自己，会把它盖掉，换个文件名")
    item, rows = cloud_item(a.path), read_book()
    if not item:
        raise PanError(f"网盘上没有 {a.path}")
    out = []
    for f in cloud_files(item).values():
        r = cover(rows, f["path"]) or new_row("")
        name = posixpath.basename(f["path"])
        out.append({"名字": name, "大小": size(f["size"]), "字节": f["size"], "日期": day(f.get("server_mtime")),
                    "种类": KIND.get(posixpath.splitext(name)[1][1:].lower(), "其他"), "用途": r["用途"], "说明": r["说明"],
                    "状态": r["状态"] or "没记", "网盘位置": f["path"]})
    out.sort(key=lambda x: x["网盘位置"])
    if a.out:
        with open(a.out, "w", encoding="utf-8-sig", newline="") as f:
            w = csv.DictWriter(f, list(out[0]) if out else ["名字"], delimiter="\t")
            w.writeheader()
            w.writerows(out)
    if a.json:
        return show(out)
    if not a.out:
        for x in out:
            print(f"{x['大小']:>9}  {x['日期']}  {x['种类']}  [{x['状态']}]  {x['网盘位置']}" + (f"  （{about}）" if (about := "：".join(y for y in (x["用途"], x["说明"]) if y)) else ""))
    print(f"共 {len(out)} 个，{size(sum(x['字节'] for x in out))}" + (f"，写进了 {a.out}" if a.out else ""))


def cmd_book(a):
    if a.file:
        p = os.path.abspath(a.file)
        if not os.path.isdir(os.path.dirname(p)):
            raise PanError(f"没有这个文件夹：{os.path.dirname(p)}")
        os.makedirs(HOME, exist_ok=True)
        with open(os.path.join(HOME, "book.txt"), "w", encoding="utf-8") as f:
            f.write(p)
    print(f"清单在 {book_path()}，记了 {len(read_book())} 项")


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    s = ap.add_subparsers(dest="cmd", required=True)
    js = lambda p: p.add_argument("--json", action="store_true")
    for n in ("login", "logout", "status"):
        s.add_parser(n)
    p = s.add_parser("ls"); p.add_argument("path"); p.add_argument("--dirs", action="store_true"); js(p)
    p = s.add_parser("tree"); p.add_argument("path"); p.add_argument("--depth", type=int, default=2)
    p = s.add_parser("find"); p.add_argument("key"); p.add_argument("--dir"); js(p)
    p = s.add_parser("mkdir"); p.add_argument("path")
    for n in ("mv", "cp"):
        p = s.add_parser(n); p.add_argument("src"); p.add_argument("dst"); p.add_argument("--name"); p.add_argument("--go", action="store_true")
    p = s.add_parser("rename"); p.add_argument("src"); p.add_argument("name"); p.add_argument("--go", action="store_true")
    for n in ("up", "down"):
        p = s.add_parser(n); p.add_argument("src"); p.add_argument("dst"); p.add_argument("--go", action="store_true"); js(p)
        if n == "up":
            p.add_argument("--for", dest="use"); p.add_argument("--text")
    p = s.add_parser("check"); p.add_argument("local"); p.add_argument("path"); p.add_argument("--fast", action="store_true"); js(p)
    p = s.add_parser("note"); p.add_argument("path"); p.add_argument("--for", dest="use"); p.add_argument("--text"); p.add_argument("--from", dest="local")
    p = s.add_parser("list"); p.add_argument("path", nargs="?", default="/"); p.add_argument("--state", choices=STATES); js(p)
    p = s.add_parser("refresh"); p.add_argument("path", nargs="?", default="/")
    p = s.add_parser("files"); p.add_argument("path"); p.add_argument("--out"); js(p)
    p = s.add_parser("book"); p.add_argument("file", nargs="?")
    a = ap.parse_args()
    if os.name != "nt":
        sys.exit("目前只支持 Windows（登录信息用 Windows 的 DPAPI 加密）")
    try:
        globals()["cmd_" + a.cmd](a)
    except PanError as e:
        sys.exit("没成功：" + str(e))


if __name__ == "__main__":
    main()
