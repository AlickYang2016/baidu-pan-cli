#!/usr/bin/env python3
"""百度网盘命令行。只连百度官方接口，只用 Python 自带的库，扫码登录，没有删除功能。

  python -X utf8 baidu_pan.py login              扫码登录（弹出一个独立的浏览器窗口）
  python -X utf8 baidu_pan.py status             登录还剩几天、网盘用了多少
  python -X utf8 baidu_pan.py ls /路径 [--dirs]
  python -X utf8 baidu_pan.py tree /路径 [--depth 2]
  python -X utf8 baidu_pan.py find 关键词 [--dir /路径]
  python -X utf8 baidu_pan.py mkdir /路径
  python -X utf8 baidu_pan.py mv  /原路径 /目标文件夹 [--name 新名字] [--go]
  python -X utf8 baidu_pan.py cp  /原路径 /目标文件夹 [--name 新名字] [--go]
  python -X utf8 baidu_pan.py rename /原路径 新名字 [--go]
  python -X utf8 baidu_pan.py logout             删掉本机存的登录

「同步」里的文件夹在 /_pcs_.workspace/ 下。find 不写 --dir 就全盘一起搜。
mv / cp / rename 不加 --go 只预览。碰到同名就停下，不覆盖。
安全：不经手密码。登录用一次性的浏览器资料夹，用完删掉；拿到的令牌用 Windows 账户加密（DPAPI）
存在 ~/.baidu_pan/，换电脑、换 Windows 用户都解不开，不进 Git，也不显示。
令牌约 30 天到期，到期再扫一次。随时可在 https://passport.baidu.com/v6/appAuthority 解除授权（应用名 mcp_server）。
"""
import argparse, ctypes, json, os, posixpath, shutil, subprocess, sys, tempfile, time
import urllib.error, urllib.parse, urllib.request
from ctypes import wintypes

HOME = os.path.join(os.path.expanduser("~"), ".baidu_pan")
STORE = os.path.join(HOME, "login.bin")
API = "https://pan.baidu.com"
SYNC = "/_pcs_.workspace"    # what the client shows as 「同步」
# client_id published by Baidu in https://github.com/baidu-netdisk/mcp for personal users
AUTH = ("https://openapi.baidu.com/oauth/2.0/authorize?response_type=token"
        "&client_id=QHOuRXiepJBMjtk0esLhrPoNlQyYd0mF&redirect_uri=oob&scope=basic,netdisk")
SIGNIN = "https://pan.baidu.com/login"
DONE = "https://openapi.baidu.com/oauth/2.0/login_success"


class PanError(Exception):
    pass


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
            raise PanError(f"百度返回 HTTP {e.code}") from None
    except Exception as e:
        raise PanError(f"连不上百度（{type(e).__name__}）") from None
    n = out.get("errno", 0)
    if n:
        detail = sorted({i.get("errno") for i in out.get("info") or [] if isinstance(i, dict) and i.get("errno")})
        raise PanError("；".join(ERR.get(c, "百度报错") + f"（{c}）" for c in ([n] + detail)))
    return out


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
                             "--no-default-browser-check", "--disable-extensions", "--disable-sync",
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
        subprocess.run(["taskkill", "/PID", str(proc.pid), "/T", "/F"], capture_output=True)
        for _ in range(10):
            shutil.rmtree(prof, ignore_errors=True)
            if not os.path.exists(prof):
                break
            time.sleep(0.5)
        else:
            print(f"!! 临时浏览器资料夹没删干净，请手动删：{prof}")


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
    n = 0
    for root in ([norm(a.dir)] if a.dir else ["/", SYNC]):
        page = 0
        while True:
            page += 1
            r = call("/rest/2.0/xpan/file", {"method": "search", "key": a.key, "dir": root, "recursion": 1,
                                             "page": page, "num": 500})
            for f in r["list"]:
                if root == "/" and not a.dir and f["path"].startswith(SYNC + "/"):
                    continue
                print(line(f) + f["path"])
                n += 1
            if not r.get("has_more") or not r["list"]:
                break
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
    if not go:
        print("预览（没有执行，加 --go 才动）：" + text)
        return
    call("/rest/2.0/xpan/file", {"method": "filemanager", "opera": op},
         {"async": 0, "ondup": "fail", "filelist": json.dumps([item], ensure_ascii=False)})
    for _ in range(5):
        if name in names(dst) and (op == "copy" or posixpath.basename(src) not in names(posixpath.dirname(src))):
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


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    s = ap.add_subparsers(dest="cmd", required=True)
    for n in ("login", "logout", "status"):
        s.add_parser(n)
    p = s.add_parser("ls"); p.add_argument("path"); p.add_argument("--dirs", action="store_true")
    p = s.add_parser("tree"); p.add_argument("path"); p.add_argument("--depth", type=int, default=2)
    p = s.add_parser("find"); p.add_argument("key"); p.add_argument("--dir")
    p = s.add_parser("mkdir"); p.add_argument("path")
    for n in ("mv", "cp"):
        p = s.add_parser(n); p.add_argument("src"); p.add_argument("dst"); p.add_argument("--name"); p.add_argument("--go", action="store_true")
    p = s.add_parser("rename"); p.add_argument("src"); p.add_argument("name"); p.add_argument("--go", action="store_true")
    a = ap.parse_args()
    if os.name != "nt":
        sys.exit("目前只支持 Windows（登录信息用 Windows 的 DPAPI 加密）")
    try:
        globals()["cmd_" + a.cmd](a)
    except PanError as e:
        sys.exit("没成功：" + str(e))


if __name__ == "__main__":
    main()
