"""清单和下载保护的离线测试：只用临时目录和模拟数据，不登录，不联网。  python -X utf8 -m unittest test_book -v"""
import contextlib, errno, hashlib, http.client, io, itertools, os, shutil, tempfile, types, unittest
from argparse import Namespace
from unittest import mock

import baidu_pan as b


def row(path, **new):
    return dict(b.new_row(path), **new)


def quiet(fn, *args):
    o = io.StringIO()
    with contextlib.redirect_stdout(o):
        fn(*args)
    return o.getvalue()


class Case(unittest.TestCase):
    def setUp(self):
        self.d = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, b.long(self.d), True)
        home = os.path.join(self.d, "home")
        self.book = os.path.join(self.d, "清单.tsv")
        self.use(mock.patch.dict(os.environ, {"BAIDU_PAN_BOOK": self.book}))
        self.use(mock.patch.multiple(b, HOME=home, STORE=os.path.join(home, "login.bin"), WAIT=0))
        self.use(mock.patch.object(b.urllib.request, "urlopen", side_effect=AssertionError("测试不许联网")))

    def use(self, patch):
        self.addCleanup(patch.stop)
        return patch.start()

    def write(self, *rows, head=None):
        """Write the list by hand, the way a person or a merge would."""
        text = "".join("\t".join(r) + "\n" for r in [head or b.COLS, *[list(r.values()) for r in rows]])
        with open(self.book, "wb") as f:
            f.write(text.encode("utf-8-sig"))
        return self.raw()

    def raw(self, path=None):
        with open(path or self.book, "rb") as f:
            return f.read()

    def assertClean(self):
        self.assertFalse(os.path.exists(self.book + ".lock"), "锁没放开")
        import glob
        self.assertFalse(glob.glob(glob.escape(self.book) + ".*.tmp"), "临时文件没清掉")
        self.assertFalse(os.path.exists(self.book + ".tmp"), "临时文件没清掉")

    def assertUntouched(self, old):
        self.assertEqual(self.raw(), old)
        self.assertClean()

    def assertRefused(self, text, fn, *args):
        with self.assertRaises(b.PanError) as c:
            quiet(fn, *args)
        self.assertIn(text, str(c.exception))
        return str(c.exception)


class Reading(Case):
    def refuse(self, text, old):
        """Both ways in must refuse, and leave the file alone."""
        self.assertRefused(text, b.read_book)
        with self.assertRaises(b.PanError):
            with b.Book():
                self.fail("坏清单不该交给调用方")
        self.assertUntouched(old)

    def test_no_file_is_an_empty_list(self):
        self.assertEqual(b.read_book(), {})

    def test_good_rows_and_blank_lines(self):
        self.write(row("/a", 用途="成片"), row("/b", 说明='带"引号"'))
        with open(self.book, "ab") as f:
            f.write(b"\n\r\n")
        got = b.read_book()
        self.assertEqual(list(got), ["/a", "/b"])
        self.assertEqual((got["/a"]["用途"], got["/b"]["说明"]), ("成片", '带"引号"'))

    def test_duplicate_path_is_refused(self):
        self.refuse("重复", self.write(row("/a", 说明="第一行"), row("/b"), row("/a", 说明="第二行")))

    def test_empty_path_is_refused(self):
        for p in ("", "  "):
            with self.subTest(p=p):
                self.refuse("是空的", self.write(row("/a"), row(p, 说明="不能丢")))

    def test_line_split_by_a_newline_or_tab_is_refused(self):
        for p in ("/a\nb", "/a\rb", "/a\tb"):
            with self.subTest(p=p):
                self.refuse("格式不对", self.write(row(p)))

    def test_relative_path_is_refused(self):
        self.refuse("要以 / 开头", self.write(row("relative")))

    def test_nul_is_refused(self):
        self.refuse("格式不对", self.write(row("/a\0b")))

    def test_wrong_head_is_refused(self):
        self.refuse("格式不对", self.write(row("/a"), head=b.COLS[::-1]))

    def test_empty_file_is_refused(self):
        open(self.book, "wb").close()
        self.refuse("格式不对", b"")

    def test_other_encodings_are_refused(self):
        text = "\t".join(b.COLS) + "\n"
        for enc in ("gbk", "utf-16"):
            with self.subTest(enc=enc):
                with open(self.book, "wb") as f:
                    f.write(text.encode(enc))
                self.refuse("格式不对", text.encode(enc))

    def test_unreadable_list_is_reported_and_unlocked(self):
        os.mkdir(self.book)                  # opening a folder fails on every system
        self.assertRefused("读不了清单", b.read_book)
        with self.assertRaises(b.PanError):
            with b.Book():
                self.fail("读不了就不该继续")
        self.assertClean()
        self.assertTrue(os.path.isdir(self.book))


class Writing(Case):
    def save(self, change):
        with b.Book() as rows:
            self.assertTrue(os.path.exists(self.book + ".lock"))
            change(rows)

    def add(self, r, key=None):
        return lambda rows: rows.update({r["网盘位置"] if key is None else key: r})

    def test_format_and_order(self):
        self.save(lambda rows: rows.update({p: row(p, 说明="换行\n和\t制表符") for p in ("/b", "/a  两个空格")}))
        tail = "\t" * (len(b.COLS) - 3) + "\n"
        self.assertEqual(self.raw(), ("\t".join(b.COLS) + "\n" + "".join(
            f"{p}\t\t换行 和 制表符{tail}" for p in ("/a  两个空格", "/b"))).encode("utf-8-sig"))
        self.assertClean()
        self.assertEqual(list(b.read_book()), ["/a  两个空格", "/b"])

    def test_makes_the_folder(self):
        self.book = os.path.join(self.d, "新", "清单.tsv")
        os.environ["BAIDU_PAN_BOOK"] = self.book
        self.save(self.add(row("/a")))
        self.assertEqual(list(b.read_book()), ["/a"])
        self.assertClean()

    def test_bad_paths_never_reach_the_file(self):
        old = self.write(row("/旧", 说明="留着"))
        for p in ("/a\tb", "/a\nb", "/a\rb", "/a\r\nb", "/a\n", "/a\0b", "", " "):
            with self.subTest(p=p):
                self.assertRefused("原来的没动", self.save, self.add(row(p)))
                self.assertUntouched(old)

    def test_two_keys_with_one_path_are_refused(self):
        old = self.write(row("/旧"))
        self.assertRefused("重复", self.save, self.add(row("/旧"), key="/别的"))
        self.assertUntouched(old)

    def test_bad_path_does_not_create_a_list(self):
        self.assertRefused("原来的没动", self.save, self.add(row("/a\tb")))
        self.assertFalse(os.path.exists(self.book))
        self.assertClean()

    def test_disk_full_half_way(self):
        old, real = self.write(row("/旧", 说明="留着")), open

        class Full:
            def __init__(self, f): self.f, self.n = f, 0
            def __enter__(self): return self
            def __exit__(self, *_): self.f.close()

            def write(self, text):
                self.n += 1
                if self.n > 1:
                    raise OSError(errno.ENOSPC, "full")
                return self.f.write(text)

        def opener(path, *args, **kw):
            f = real(path, *args, **kw)
            return Full(f) if str(path).endswith(".tmp") else f

        with mock.patch.object(b, "open", opener, create=True):
            self.assertRefused("原来的没动", self.save, self.add(row("/新")))
        self.assertUntouched(old)

    def test_list_open_in_another_program(self):
        old = self.write(row("/旧"))
        with mock.patch.object(b.os, "replace", side_effect=PermissionError):
            self.assertRefused("原来的没动", self.save, self.add(row("/新")))
        self.assertUntouched(old)
        self.save(self.add(row("/新")))        # and it works again afterwards
        self.assertEqual(list(b.read_book()), ["/新", "/旧"])

    def test_text_that_cannot_be_encoded(self):
        old = self.write(row("/旧"))
        self.assertRefused("原来的没动", self.save, self.add(row("/新", 说明="\ud800")))
        self.assertUntouched(old)

    def test_unrelated_tmp_file_survives(self):
        sibling = self.book + ".tmp"
        with open(sibling, "wb") as f:
            f.write(b"existing file")
        self.save(self.add(row("/new")))
        self.assertEqual(self.raw(sibling), b"existing file")
        self.assertEqual(list(b.read_book()), ["/new"])

    def test_interrupted_save_cleans_up(self):
        old = self.write(row("/旧"))
        with mock.patch.object(b.os, "replace", side_effect=KeyboardInterrupt), self.assertRaises(KeyboardInterrupt):
            self.save(self.add(row("/新")))
        self.assertUntouched(old)

    def test_error_inside_the_block_saves_nothing(self):
        old = self.write(row("/旧"))
        with self.assertRaises(ZeroDivisionError):
            self.save(lambda rows: (rows.clear(), 1 / 0))
        self.assertUntouched(old)

    def test_lock_of_another_program_is_respected(self):
        old = self.write(row("/旧"))
        with open(self.book + ".lock", "wb") as f:
            f.write(b"theirs")
        with mock.patch.object(b.time, "time", side_effect=itertools.count(0, 15)), mock.patch.object(b.time, "sleep"):
            self.assertRefused("占着", self.save, self.add(row("/新")))
        self.assertEqual(self.raw(self.book + ".lock"), b"theirs")
        self.assertEqual(self.raw(), old)


class Moving(Case):
    """mv / rename / cp against a pretend drive: {folder: names}."""
    def setUp(self):
        super().setUp()
        self.cloud = {"/": {"a", "b"}, "/a": {"x", "x2"}, "/b": set()}
        self.use(mock.patch.object(b, "names", lambda d: set(self.cloud.get(d, ()))))
        self.call = self.use(mock.patch.object(b, "call", side_effect=self.manager))

    def manager(self, path, query, body):
        item = b.json.loads(body["filelist"])[0]
        folder, name = b.posixpath.split(item["path"])
        self.cloud[item.get("dest", folder)].add(item["newname"])
        if query["opera"] != "copy":
            self.cloud[folder].remove(name)

    def mv(self, go=True, name=None):
        return b.cmd_mv, Namespace(src="/a/x", dst="/b", name=name, go=go)

    def test_rows_go_along(self):
        self.write(row("/a"), row("/a/x", 说明="甲"), row("/a/x/子", 说明="乙"), row("/a/x2", 说明="丙"))
        self.assertIn("做好了", quiet(*self.mv()))
        self.assertEqual({p: r["说明"] for p, r in b.read_book().items()}, {"/a": "", "/b/x": "甲", "/b/x/子": "乙", "/a/x2": "丙"})
        self.assertClean()

    def test_preview_changes_nothing(self):
        old = self.write(row("/a/x"))
        self.assertIn("预览", quiet(*self.mv(go=False)))
        self.call.assert_not_called()
        self.assertUntouched(old)

    def test_row_at_the_destination_is_not_replaced(self):
        for there in ("/b/x", "/b/x/子"):
            old = self.write(row("/a/x"), row("/a/x/子"), row(there, 说明="早先记的"))
            for go in (False, True):
                with self.subTest(there=there, go=go):
                    self.assertRefused("盖掉", *self.mv(go))
                    self.call.assert_not_called()
                    self.assertUntouched(old)

    def test_move_rows_checks_again_by_itself(self):
        old = self.write(row("/a/x"), row("/b/x", 说明="早先记的"))
        self.assertRefused("盖掉", b.move_rows, "/a/x", "/b/x")
        self.assertUntouched(old)

    def test_damaged_list_stops_the_move_first(self):
        old = self.write(row("/a/x"), row("/a/x"))
        self.assertRefused("重复", *self.mv())
        self.call.assert_not_called()
        self.assertUntouched(old)

    def test_new_name_the_list_cannot_hold(self):
        old = self.write(row("/a/x"))
        self.assertRefused("制表符", *self.mv(name="x\ty"))
        self.assertRefused("换行", b.cmd_rename, Namespace(src="/a/x", name="x\ny", go=True))
        self.call.assert_not_called()
        self.assertUntouched(old)

    def test_says_so_when_only_the_list_failed(self):
        old = self.write(row("/a/x"))
        with mock.patch.object(b.os, "replace", side_effect=PermissionError):
            self.assertRefused("网盘上已经做好了", *self.mv())
        self.assertEqual(self.cloud["/b"], {"x"})
        self.assertUntouched(old)

    def test_no_list_is_fine_and_none_is_made(self):
        self.assertIn("做好了", quiet(*self.mv()))
        self.assertFalse(os.path.exists(self.book))

    def test_copy_does_not_touch_the_list(self):
        old = self.write(row("/a/x"), row("/b/x"))
        self.assertIn("做好了", quiet(b.cmd_cp, self.mv()[1]))
        self.assertEqual((self.cloud["/a"], self.cloud["/b"]), ({"x", "x2"}, {"x"}))
        self.assertUntouched(old)


class Commands(Case):
    def note(self, path):
        return b.cmd_note, Namespace(path=path, use="成片", text="说明", local=None)

    def test_note(self):
        with mock.patch.object(b, "cloud_item", return_value=None):
            quiet(*self.note("/v/新"))
        r = b.read_book()["/v/新"]
        self.assertEqual((r["用途"], r["说明"], r["状态"]), ("成片", "说明", "没传"))
        self.assertClean()

    def test_note_refuses_a_bad_path_before_asking_the_drive(self):
        with mock.patch.object(b, "cloud_item") as ask:
            for p in ("/v/a\tb", "/v/a\nb"):
                with self.subTest(p=p):
                    self.assertRefused("没法记进清单", *self.note(p))
        ask.assert_not_called()
        self.assertFalse(os.path.exists(self.book))
        self.assertClean()

    def up(self, dst="/v", go=True):
        src = os.path.join(self.d, "片.txt")
        with open(src, "wb") as f:
            f.write(b"x")
        return b.cmd_up, Namespace(src=src, dst=dst, go=go, json=False, use=None, text=None)

    def test_up_checks_the_list_before_sending(self):
        old = self.write(row("/v"), row("/v"))
        with mock.patch.object(b, "compare") as compare, mock.patch.object(b, "send") as send:
            self.assertRefused("重复", *self.up())
            self.assertUntouched(old)
            os.remove(self.book)
            self.assertRefused("没法记进清单", *self.up("/v\t1"))
        compare.assert_not_called()
        send.assert_not_called()

    def test_up_preview_does_not_need_the_list(self):
        old = self.write(row("/v"), row("/v"))
        with mock.patch.object(b, "cloud_item", return_value=None), mock.patch.object(b, "send") as send:
            self.assertIn("要传 1 个", quiet(*self.up(go=False)))
        send.assert_not_called()
        self.assertUntouched(old)

    def test_check_of_an_empty_folder_keeps_the_record(self):
        self.write(row("/v", 状态="核对过", 本地大小="5", 本地文件数="1"))
        old, r = b.read_book(), {"missing": [], "different": []}
        b.log_check("/v", self.d, {}, False, r)
        self.assertEqual(b.read_book(), old)
        b.log_check("/v", self.d, {"a": 7}, False, dict(r, different=["a"]))
        got = b.read_book()["/v"]
        self.assertEqual((got["状态"], got["本地大小"]), ("有差别", "7"))

    def files(self, out):
        return b.cmd_files, Namespace(path="/v", out=out, json=False)

    def test_files_never_writes_over_the_list(self):
        old = self.write(row("/v"))
        same = os.path.join(self.d, "home", "..", "清单.tsv")
        with mock.patch.object(b, "cloud_item") as ask:
            for out in (self.book, same):
                with self.subTest(out=out):
                    self.assertRefused("清单自己", *self.files(out))
                    self.assertUntouched(old)
            os.remove(self.book)
            self.assertRefused("清单自己", *self.files(self.book))
        ask.assert_not_called()
        self.assertFalse(os.path.exists(self.book))

    def test_files_refuses_a_second_link_to_the_list(self):
        old = self.write(row("/v"))
        linked = os.path.join(self.d, "other.tsv")
        os.link(self.book, linked)
        with mock.patch.object(b, "cloud_item") as ask:
            self.assertRefused("清单自己", *self.files(linked))
        ask.assert_not_called()
        self.assertUntouched(old)

    def test_files_writes_another_table(self):
        old, out = self.write(row("/v", 用途="成片")), os.path.join(self.d, "表.tsv")
        f = {"path": "/v/a.mp4", "isdir": 0, "size": 3}
        with mock.patch.object(b, "cloud_item", return_value=f):
            quiet(*self.files(out))
        lines = self.raw(out).decode("utf-8-sig").splitlines()
        self.assertEqual(len(lines), 2)
        self.assertIn("成片", lines[1].split("\t"))
        self.assertUntouched(old)


class Names(unittest.TestCase):
    def test_names_windows_can_hold(self):
        for n in ("京都 片", "a.b.txt", ".gitignore", "console.txt", "com.txt", "com10.txt", "nul1", "x.nul", "n" * 255):
            with self.subTest(n=n):
                self.assertTrue(b.fits(n))

    def test_names_windows_cannot_hold(self):
        for n in ("", "a:b", "a?b", "a*b", "a|b", 'a"b', "a<b", "a>b", "a\\b", "a/b", "a\tb", "a\nb", "a\x01b", "a.", "a ", ".", "..",
                  "nul", "NUL.txt", "Con", "aux.tar.gz", "prn .txt", "COM1", "lpt9.log", "com¹", "CONIN$", "n" * 256, "😀" * 128):
            with self.subTest(n=n):
                self.assertFalse(b.fits(n))


class Downloading(Case):
    def setUp(self):
        super().setUp()
        self.to = os.path.join(self.d, "取回")
        os.mkdir(self.to)
        self.use(mock.patch.object(b.shutil, "disk_usage", return_value=types.SimpleNamespace(free=1 << 50)))
        self.fetch = self.use(mock.patch.object(b, "fetch"))

    def cloud(self, top, *rels):
        """A pretend cloud folder, or a single file when no names are given."""
        file = lambda p: {"path": p, "isdir": 0, "size": 5, "md5": hashlib.md5(b"hello").hexdigest(), "fs_id": 1}
        item = {"path": top, "isdir": 1, "size": 0} if rels else file(top)
        self.use(mock.patch.object(b, "cloud_item", return_value=item))
        self.use(mock.patch.object(b, "cloud_files", return_value={r: file(f"{top}/{r}") for r in rels} or {"": item}))

    def down(self, go=True):
        return b.cmd_down, Namespace(src="/随便", dst=self.to, go=go, json=False)

    def fetched(self):
        return {c.args[1] for c in self.fetch.call_args_list}

    def local(self, *names):
        return b.long(os.path.join(self.to, *names))

    def test_only_names_windows_can_hold_are_fetched(self):
        self.cloud("/资料", "好.txt", "NUL", "com1.txt", "a\tb.txt", "aux/里面.txt", "尾点./x.txt", "子/好.txt")
        self.assertRefused("5 个没动", *self.down())
        self.assertEqual(self.fetched(), {self.local("资料", "好.txt"), self.local("资料", "子", "好.txt")})

    def test_preview_lists_them_and_fetches_nothing(self):
        self.cloud("/资料", "好.txt", "nul.txt")
        text = quiet(*self.down(go=False))
        self.assertIn("要下载 1 个", text)
        self.assertIn("nul.txt", text)
        self.fetch.assert_not_called()
        self.assertEqual(os.listdir(self.to), [])

    def test_folders_above_do_not_matter(self):
        self.cloud("/旧资料./好.txt")
        quiet(*self.down())
        self.assertEqual(self.fetched(), {self.local("好.txt")})

    def test_name_of_the_chosen_folder_matters(self):
        self.cloud("/上级/资料.", "好.txt")
        self.assertRefused("1 个没动", *self.down())
        self.fetch.assert_not_called()

    def test_local_file_is_kept(self):
        self.cloud("/好.txt")
        with open(self.local("好.txt"), "wb") as f:
            f.write(b"mine!")
        self.assertRefused("1 个没动", *self.down())
        self.fetch.assert_not_called()
        self.assertEqual(self.raw(self.local("好.txt")), b"mine!")


class Fetching(Case):
    DATA = b"hello"

    def setUp(self):
        super().setUp()
        self.to = os.path.join(self.d, "取回")
        os.mkdir(self.to)
        self.file = {"path": "/v/a", "size": 5, "md5": hashlib.md5(self.DATA).hexdigest(), "fs_id": 1}
        self.use(mock.patch.object(b, "call", return_value={"list": [{"dlink": "https://example.invalid/dl?id=1"}]}))
        self.use(mock.patch.object(b, "load_login", return_value={"t": "FAKE.tok-1"}))

    def get(self, reply, name="a"):
        with mock.patch.object(b.urllib.request, "urlopen", side_effect=lambda *a, **k: reply()):
            b.fetch(self.file, b.long(os.path.join(self.to, name)))

    def put(self, name, data):
        with open(os.path.join(self.to, name), "wb") as f:
            f.write(data)

    def inside(self):
        return {n: self.raw(b.long(os.path.join(self.to, n))) for n in os.listdir(self.to)}

    def test_somebody_elses_part_file_survives(self):
        self.put("a.part", b"not ours")
        self.get(lambda: io.BytesIO(self.DATA))
        self.assertEqual(self.inside(), {"a": self.DATA, "a.part": b"not ours"})

    def test_damaged_download_leaves_nothing(self):
        self.put("a.part", b"not ours")
        self.assertRefused("核对不上", self.get, lambda: io.BytesIO(b"hellO"))
        self.assertEqual(self.inside(), {"a.part": b"not ours"})

    def test_existing_file_is_not_replaced(self):
        self.put("a", b"mine!")
        self.assertRefused("同名", self.get, lambda: io.BytesIO(self.DATA))
        self.assertEqual(self.inside(), {"a": b"mine!"})

    def test_broken_line_is_retried_then_reported_without_the_token(self):
        class Broken(io.BytesIO):
            def read(self, *_):
                raise http.client.IncompleteRead(b"")

        replies = iter([Broken(), io.BytesIO(self.DATA)])
        self.get(lambda: next(replies))
        self.assertEqual(self.inside(), {"a": self.DATA})
        text = self.assertRefused("下载断了", self.get, Broken, "b")
        self.assertNotIn("FAKE", text)
        self.assertEqual(self.inside(), {"a": self.DATA})

    def test_longest_name(self):
        name = "n" * 251 + ".txt"
        self.get(lambda: io.BytesIO(self.DATA), name)
        self.assertEqual(self.inside(), {name: self.DATA})


if __name__ == "__main__":
    unittest.main()
