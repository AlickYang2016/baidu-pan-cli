# baidu-pan-cli

**在 Windows 命令行里整理、上传、核对百度网盘。手机扫码登录，不用输密码，不用申请开发者账号。**

[English](#english)

网盘里文件多了，在客户端里一个个点着改名、挪位置很慢。这个工具让你用一行命令（或者让 AI 助手替你）查找、移动、复制、改名，直接在云端完成，不用把文件下载到电脑。它也能上传，并确认网盘上的内容和电脑里的一样，再用一张清单记住每样东西是什么、传到哪一步了。

- **运行只需一个文件**，只用 Python 自带的库，不用装别的东西
- **能管整个网盘**，包括「同步空间」
- **不下载就能核对**：按文件内容比，不只看名字和大小
- **有清单**：名字、大小、用途、说明、进度，表格文件，人和 AI 都能读
- **没有删除功能**，碰到同名就停下，移动、复制、改名、上传和下载默认只预览

> 个人项目，不是百度官方产品。

## 三步开始

需要：Windows、[Python 3.9 以上](https://www.python.org/downloads/)、Chrome 或 Edge、手机上的百度网盘 App。

**1. 下载** [baidu_pan.py](baidu_pan.py)（打开后点右上角的下载按钮），在它所在的文件夹打开终端。

**2. 登录**

```powershell
python -X utf8 baidu_pan.py login
```

会弹出一个浏览器窗口：点「去登录」→ 用手机百度网盘 App 扫码 → 在新打开的页面点「授权」。窗口会自己关掉。

**3. 试一下**

```powershell
python -X utf8 baidu_pan.py ls /
```

## 能做什么

| 想做的事 | 命令 |
|---|---|
| 看一个文件夹里有什么 | `ls "/照片"` |
| 看两层目录 | `tree "/照片" --depth 2` |
| 全盘找文件 | `find 毕业照` |
| 新建文件夹 | `mkdir "/照片/2026"` |
| 移动 | `mv "/照片/a.jpg" "/照片/2026" --go` |
| 移动并改名 | `mv "/照片/a.jpg" "/照片/2026" --name "日落.jpg" --go` |
| 复制 | `cp "/照片/a.jpg" "/备份" --go` |
| 改名 | `rename "/照片/a.jpg" "日落.jpg" --go` |
| 上传文件或整个文件夹 | `up "D:/成片/京都" "/我的视频" --go` |
| 下载 | `down "/我的视频/京都" "D:/取回" --go` |
| 比较电脑和网盘是不是一样 | `check "D:/成片/京都" "/我的视频/京都"` |
| 记一笔、看清单、更新状态 | `note`、`list`、`refresh`，见[清单](#清单什么东西传到哪了) |
| 把每个文件列成表 | `files "/我的视频" --out 表.tsv` |
| 看或改清单存在哪 | `book`、`book "D:/我的仓库/清单.tsv"` |
| 看容量、登录还剩几天 | `status` |
| 退出登录 | `logout` |

新建文件夹会直接执行。每条前面都要加 `python -X utf8 baidu_pan.py`。`ls`、`find`、`list`、`files`、`check`、`up`、`down` 可以加 `--json`。没全部成功时，退出码不是 0。

**移动、复制、改名、上传和下载不加 `--go` 就只预览**，先看清楚要动什么：

```text
> python -X utf8 baidu_pan.py mv "/照片/a.jpg" "/照片/2026"
预览（没有执行，加 --go 才动）：移动 /照片/a.jpg → /照片/2026/a.jpg
```

客户端里「同步」那一栏，对应的路径是 `/_pcs_.workspace/`。在这里改名或移动，开着同步的电脑会跟着变，大文件可能要重新下载。

## 里面怎么分工

全部代码都在 `baidu_pan.py` 里。下图的方框是里面的函数和类，箭头是数据的去向：

```mermaid
flowchart TD
    USER["终端或 AI 助手"] --> MAIN["main：解析参数，分发到 cmd_*"]

    subgraph AUTHZ["登录"]
        GRAB["grab：一次性浏览器窗口，扫码并授权"]
        STORE[("login.bin：DPAPI 加密的令牌")]
        GRAB -->|"save_login"| STORE
    end

    subgraph CMDS["命令"]
        VIEW["cmd_ls / cmd_tree / cmd_find / cmd_mkdir / cmd_status"]
        MANAGE["manage：移动、复制、改名，前后各看一遍"]
        UP["cmd_up：run_jobs 调 send"]
        DOWN["cmd_down：fits 查名字，run_jobs 调 fetch"]
        CHECK["cmd_check"]
        LISTCMD["cmd_note / cmd_list / cmd_refresh / cmd_files"]
    end

    subgraph CORE["核对"]
        LOCALF["local_files：本地文件和大小"]
        CLOUDF["cloud_item / cloud_files：网盘文件、大小、校验值"]
        COMPARE["compare"]
        DIGEST["digests / same：按内容比"]
        LOCALF --> COMPARE
        CLOUDF --> COMPARE
        COMPARE <--> DIGEST
    end

    subgraph BOOKS["清单"]
        BOOK["read_book / Book：检查、加锁、整份替换"]
        TSV[("清单.tsv")]
        BOOK <--> TSV
    end

    DISK[("本地文件")]
    CALL["call / listing：查看和整理的请求"]
    PAN["pan.baidu.com"]
    PCS["d.pcs.baidu.com 或百度给的下载地址"]

    MAIN -->|"cmd_login"| GRAB
    MAIN --> VIEW & MANAGE & UP & DOWN & CHECK & LISTCMD
    STORE -->|"load_login"| CALL
    VIEW & MANAGE --> CALL
    CALL <--> PAN
    CALL --> CLOUDF
    DISK --> LOCALF
    COMPARE -->|"缺的、不同的、一样的"| UP & CHECK
    CLOUDF --> DOWN & LISTCMD
    UP -->|"分片"| PCS
    PCS -->|"临时文件，核对后才改成正式名字"| DOWN
    DOWN --> DISK
    MANAGE -->|"move_rows"| BOOK
    UP -->|"log_upload"| BOOK
    CHECK -->|"log_check"| BOOK
    LISTCMD <-->|"look 更新状态"| BOOK
```

上传和下载的请求也带同一个令牌，为了图清楚没有画出来。

## 上传、下载和核对

```powershell
python -X utf8 baidu_pan.py up "D:/成片/京都" "/我的视频" --for 成片 --text "无水印母版" --go
```

这会传成 `/我的视频/京都/…`。注意 `up` 后面写的是「放进哪个文件夹」，`check` 后面写的是**同一个东西**在网盘里的完整位置。

- 传完会到网盘上再看一遍，逐个核对内容。
- 中途断了，再运行同一条命令，只补没传完的文件。
- 网盘上有同名但内容不同的文件，会列出来，不覆盖。
- 指向别处的文件夹链接不会跟进去，会列在「跳过」里。`desktop.ini`、`Thumbs.db`、`.DS_Store` 直接略过。

下载时：

- 先写进同一个文件夹里的临时文件（`.baidu_pan_….part`），内容核对过才改成正式名字。核对不上就不留下。程序被强行关掉时可能剩下这种临时文件，可以手动删。
- 本地已有同名但内容不同的文件，会列出来，不动它。
- 名字 Windows 存不了的，也会列出来，不下载：含 `< > : " \ | ? *` 或控制字符，结尾是点或空格，`NUL`、`CON`、`COM1` 这类设备名（加了扩展名也算），或者名字太长。先在网盘里改名再下载。
- 目标盘要在文件大小之外多留 1 GB。

`check` 要把本地文件从头读一遍，大文件多就要等；只想快速看缺不缺，加 `--fast`（只比名字和大小）。

**怎么做到不下载就核对的？** 百度会给出每个文件的校验值，但打乱过，而且大文件用的是「各分片校验值再算一次」。工具把它还原，并按 4、16、32 MB 三种分片各算一遍来比。早先用官方客户端、手机和本工具传的一百多个真实文件试过，都对得上。万一碰到没见过的传法，可能把一样的报成不一样，这时下载下来比一次才能定。

## 清单：什么东西，传到哪了

每个文件或文件夹记一行。上传时加 `--for`、`--text` 就会记；已经在网盘上的，或打算传但还没传的，用 `note` 记：

```powershell
python -X utf8 baidu_pan.py note "/我的视频/大阪" --for 成片 --text "等定稿" --from "D:/成片/大阪"
python -X utf8 baidu_pan.py list
```

```text
[核对过]    3.2 GB  /我的视频/京都
      成片：无水印母版
[没传]      1.7 GB  /我的视频/大阪
      成片：等定稿
————————————————————
没传：1 项
核对过：1 项
```

| 状态 | 意思 |
|---|---|
| 没传 | 只记了一笔，网盘上还没有 |
| 传了一部分 | 网盘上的比本地少 |
| 已传没核对 | 网盘上有，没和本地比过内容，或者核对以后又变了 |
| 核对过 | 和本地逐个比过内容，一样 |
| 有差别 | 有同名但内容不同的文件 |
| 网盘上没有了 | 以前有，现在找不到 |

- `list --state 没传` 只看还没传的。`refresh` 到网盘上重新看一遍再更新状态。
- `files "/我的视频" --out 表.tsv` 把里面每个文件列成表：名字、大小、日期、种类、用途、说明、状态。用途和说明没单独记的，沿用上级文件夹的。`.tsv` 能用 Excel 打开。`--out` 指向已有的表会重写它，但不能指向清单自己。
- 用本工具移动或改名，清单会跟着改。在客户端里改的，它不知道，会显示「网盘上没有了」。
- 清单默认在 `~/.baidu_pan/清单.tsv`。两台电脑想共用，就把它放进一个**私有**的 Git 仓库，每台运行一次 `book "D:/我的仓库/清单.tsv"`。别放进公开仓库。也可以用环境变量 `BAIDU_PAN_BOOK` 指定位置，它优先。

**维护清单时**，优先使用工具。解决合并冲突时请保留 UTF-8 编码、制表符分隔和原来的列。网盘位置必须以 / 开头，每行唯一，不能含换行或制表符。

碰到下面的情况，工具会停下并说明原因，不会自己猜，也不会丢掉哪一行：

- 清单格式不对，比如有合并冲突、重复的位置、空的位置、别的编码。先修好再用；移动、改名和加了 `--go` 的上传会在动网盘之前就停下。
- 移动或改名后的位置，清单里已经有另一行。先在清单里改好那一行。
- 清单写不进去，比如正被 Excel 打开、磁盘满了。原来的清单不变。移动已经在网盘上做完的，会明说只有清单没跟着改。
- 另一个程序正占着清单（旁边有 `.lock` 文件）。最多等约 20 秒；确定没有程序在用，再手动删掉它。

## 登录是怎么做到不碰密码的

百度给第三方工具的授权页只有密码和短信两种登录，没有扫码；网盘首页有扫码，但扫完不会给工具发令牌。这个工具把两步接了起来：

```mermaid
flowchart TD
    A["打开一次性的浏览器窗口"] --> B["网盘首页：手机扫码"]
    B --> C["百度授权页：已经登录，点「授权」"]
    C --> D["从结果页地址取出令牌"]
    D --> E["加密存在本机，关窗口，删掉浏览器资料"]
```

授权用的是百度在官方 MCP 仓库 [baidu-netdisk/mcp](https://github.com/baidu-netdisk/mcp) 里公开给个人用户的应用，所以不用自己实名申请。

## 安全

- **密码**：工具不要密码。登录在百度自己的网页上完成。
- **令牌**：相当于一把临时钥匙，约 30 天到期。用 Windows 的 DPAPI 加密后存在 `~/.baidu_pan/`，拷到别的电脑或换个 Windows 用户都解不开，所以每台电脑要各扫一次码。命令输出和报错里不会显示它。
- **网络**：命令只连百度：查看和整理走 `pan.baidu.com`，上传和下载同步空间里的文件走 `d.pcs.baidu.com`，其他下载走百度给的下载地址。登录窗口打开的是百度自己的网页。没有中间服务器，不收集数据。
- **随时取消**：在[百度授权管理页](https://passport.baidu.com/v6/appAuthority)解除 `mcp_server`。`logout` 只删本机的令牌。

也要知道这几点：

- 授权范围是读写**整个**网盘，这个授权没有更小的范围可选。没有删除功能，是这个工具自己的限制，不是令牌的限制。
- 令牌防不住已经在你的 Windows 账户下运行的恶意程序。
- 登录那几分钟，临时浏览器会在本机开一个调试端口，用来读结果页的地址，登录完就关。
- 百度的接口要求把令牌放在请求地址里，走 HTTPS 加密传输。

## 和现成工具的区别

2026 年 12 月查的，以各项目的最新说明为准：

| | 登录 | 能管的范围 | Windows |
|---|---|---|---|
| **baidu-pan-cli** | 手机扫码 | 整个网盘 | 支持 |
| [bdpan](https://github.com/baidu-netdisk/bdpan-storage)（百度官方命令行） | 网页授权 | 只有 `/apps/bdpan/` 一个文件夹 | 要用 WSL |
| [百度官方 MCP](https://github.com/baidu-netdisk/mcp) | 网页授权，自己把令牌写进配置文件 | 整个网盘 | 支持 |

这里没做分享链接，要用请看上面两个官方工具。

## 给 AI 助手用

Claude Code、Codex 这类能运行命令的助手可以直接用。规则和例子写在 [AGENTS.md](AGENTS.md)。你自己先扫码登录，再告诉它：

> 先读 AGENTS.md，再用 `baidu_pan.py` 整理我的百度网盘。先用 `tree` 看结构，改动先不加 `--go`，把预览给我看，我同意了再执行。

## 常见问题

**授权页还是要我输密码？** 说明扫码没成功。关掉窗口，重新运行 `login`。

**在 Git Bash 里路径报错？** 先运行 `export MSYS_NO_PATHCONV=1`，不然它会把 `/照片` 改成 Windows 路径。

**以后会不会失效？** 有可能。官方说明把这个个人授权标为「限时体验」，百度收回或者改了登录页，就要跟着改。

**Mac 或 Linux 能用吗？** 现在不能，加密存储用的是 Windows 的功能。

## 测试

```powershell
python -X utf8 -m unittest test_book -v
python -X utf8 test_offline.py
```

两组都不用账号，也不碰真网盘：

- `test_book.py`：清单的读写、加锁和失败保护，移动时清单怎么跟着改，下载时的名字检查和临时文件。只用临时文件夹和模拟数据。
- `test_offline.py`：在本机搭一个假的登录页和假网盘，走一遍登录、整理、上传、下载、核对和清单。要在 Windows 上跑，登录那一项会用到 Chrome 或 Edge。

早先的版本也用真账号试过登录、列目录、搜索、新建文件夹、移动、复制、改名、重名拦截、上传、下载、核对和清单。离线测试代替不了这种试用，百度的接口变了它看不出来。

---

## English

A single-file Windows command line for **Baidu Netdisk (百度网盘)**: list, search, move, copy and rename in the cloud, upload and download with content checks, compare a local folder with the drive without downloading it, and keep a TSV list of what each item is and how far its backup got. The tool's messages are in Chinese.

**Why:** Baidu's authorization page for third-party tools offers only password or SMS sign-in. The Netdisk home page offers QR sign-in, but gives tools no token. This tool joins the two: it opens a throw-away browser profile, you scan the QR code on the home page, then click 授权 (Authorize) on Baidu's page. It reads the token from the result page, encrypts it with Windows DPAPI and deletes the browser profile. It uses the client ID that Baidu publishes for personal users in its [official MCP repository](https://github.com/baidu-netdisk/mcp), so you need no developer account.

```powershell
python -X utf8 baidu_pan.py login
python -X utf8 baidu_pan.py ls /
python -X utf8 baidu_pan.py mv "/photos/a.jpg" "/photos/2026"        # preview only
python -X utf8 baidu_pan.py mv "/photos/a.jpg" "/photos/2026" --go   # do it
python -X utf8 baidu_pan.py up "D:/photos/2026" "/photos" --go           # upload, then verify
python -X utf8 baidu_pan.py check "D:/photos/2026" "/photos/2026"        # compare contents
```

**Safety:** no password handling, no delete command, no overwriting of files on the drive or of downloads, and no server in between. The token lasts about 30 days and covers your whole drive, so treat this computer accordingly. Revoke it any time on [Baidu's authorization page](https://passport.baidu.com/v6/appAuthority) (`mcp_server`).

**The list:** a damaged list (duplicate or empty paths, merge conflicts, another encoding) is reported and left as it is, and a failed save keeps the old one. Downloads skip names that Windows cannot hold, such as `NUL.txt`, and report them.

**Tests:** `python -X utf8 -m unittest test_book -v` and `python -X utf8 test_offline.py`. Neither needs an account. The [diagram above](#里面怎么分工) shows how the parts fit together.

Needs Windows, Python 3.9+, and Chrome or Edge. Unofficial; not affiliated with Baidu.

## License

[MIT](LICENSE)
