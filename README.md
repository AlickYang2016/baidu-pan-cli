# baidu-pan-cli

**在 Windows 命令行里整理百度网盘。手机扫码登录，不用输密码，不用申请开发者账号。**

[English](#english)

网盘里文件多了，在客户端里一个个点着改名、挪位置很慢。这个工具让你用一行命令（或者让 AI 助手替你）查找、移动、复制、改名，直接在云端完成，不用把文件下载到电脑。

- **只有一个文件**，只用 Python 自带的库，不用装别的东西
- **能管整个网盘**，包括「同步空间」
- **没有删除功能**，碰到同名就停下，移动、复制和改名默认只预览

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
| 看容量、登录还剩几天 | `status` |
| 退出登录 | `logout` |

每条前面都要加 `python -X utf8 baidu_pan.py`。

**移动、复制和改名不加 `--go` 就只预览**，先看清楚要动什么：

```text
> python -X utf8 baidu_pan.py mv "/照片/a.jpg" "/照片/2026"
预览（没有执行，加 --go 才动）：移动 /照片/a.jpg → /照片/2026/a.jpg
```

客户端里「同步」那一栏，对应的路径是 `/_pcs_.workspace/`。在这里改名或移动，开着同步的电脑会跟着变，大文件可能要重新下载。

## 登录是怎么做到不碰密码的

百度给第三方工具的授权页只有密码和短信两种登录，没有扫码；网盘首页有扫码，但扫完不会给工具发令牌。这个工具把两步接了起来：

```mermaid
flowchart LR
    A[打开一次性的<br/>浏览器窗口] --> B[网盘首页<br/>手机扫码]
    B --> C[百度授权页<br/>已经登录<br/>只需点「授权」]
    C --> D[从结果页地址<br/>取出令牌]
    D --> E[用 Windows 加密<br/>存在本机]
    D --> F[关掉窗口<br/>删掉浏览器资料]
```

授权用的是百度在官方 MCP 仓库 [baidu-netdisk/mcp](https://github.com/baidu-netdisk/mcp) 里公开给个人用户的应用，所以不用自己实名申请。

## 安全

- **密码**：工具不要密码。登录在百度自己的网页上完成。
- **令牌**：相当于一把临时钥匙，约 30 天到期。用 Windows 的 DPAPI 加密后存在 `~/.baidu_pan/`，拷到别的电脑或换个 Windows 用户都解不开。命令输出和报错里不会显示它。
- **网络**：只连 `pan.baidu.com` 和 `openapi.baidu.com`，没有中间服务器，不收集数据。
- **随时取消**：在[百度授权管理页](https://passport.baidu.com/v6/appAuthority)解除 `mcp_server`。`logout` 只删本机的令牌。

也要知道这几点：

- 授权范围是读写**整个**网盘，百度没有提供更小的范围。没有删除功能，是这个工具自己的限制，不是令牌的限制。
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

要上传、下载、分享，请用上面两个官方工具，这里没做。

## 给 AI 助手用

Claude Code、Codex 这类能运行命令的助手可以直接用。你自己先扫码登录，再告诉它：

> 用 `python -X utf8 baidu_pan.py` 整理我的百度网盘。先用 `tree` 看结构，移动和改名先不加 `--go`，把预览给我看，我同意了再执行。

## 常见问题

**授权页还是要我输密码？** 说明扫码没成功。关掉窗口，重新运行 `login`。

**在 Git Bash 里路径报错？** 先运行 `export MSYS_NO_PATHCONV=1`，不然它会把 `/照片` 改成 Windows 路径。

**以后会不会失效？** 有可能。官方说明把这个个人授权标为「限时体验」，百度收回或者改了登录页，就要跟着改。

**Mac 或 Linux 能用吗？** 现在不能，加密存储用的是 Windows 的功能。

## 测试

```powershell
python -X utf8 test_offline.py
```

在本机搭一个假的登录页和假网盘来测，不用账号，也不碰真网盘。发布前也用真账号试过登录、列目录、搜索、新建文件夹、移动、复制、改名和重名拦截。

---

## English

A single-file Windows command line for organising **Baidu Netdisk (百度网盘)**: list, search, move, copy and rename in the cloud, without downloading anything. The tool's messages are in Chinese.

**Why:** Baidu's authorization page for third-party tools offers only password or SMS sign-in. The Netdisk home page offers QR sign-in, but gives tools no token. This tool joins the two: it opens a throw-away browser profile, you scan the QR code on the home page, then click 授权 (Authorize) on Baidu's page. It reads the token from the result page, encrypts it with Windows DPAPI and deletes the browser profile. It uses the client ID that Baidu publishes for personal users in its [official MCP repository](https://github.com/baidu-netdisk/mcp), so you need no developer account.

```powershell
python -X utf8 baidu_pan.py login
python -X utf8 baidu_pan.py ls /
python -X utf8 baidu_pan.py mv "/photos/a.jpg" "/photos/2026"        # preview only
python -X utf8 baidu_pan.py mv "/photos/a.jpg" "/photos/2026" --go   # do it
```

**Safety:** no password handling, no delete command, no overwriting, and no server in between. The token lasts about 30 days and covers your whole drive, so treat this computer accordingly. Revoke it any time on [Baidu's authorization page](https://passport.baidu.com/v6/appAuthority) (`mcp_server`).

Needs Windows, Python 3.9+, and Chrome or Edge. Unofficial; not affiliated with Baidu.

## License

[MIT](LICENSE)
