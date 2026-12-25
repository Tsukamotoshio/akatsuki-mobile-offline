# 暁の軌跡モバイル 离线版

让已经停服的日服手游（`com.userjoy.brcmjp` 1.1.52）单机运行。服务器装在游戏应用里，打开游戏就能玩，不用联网，也不用电脑。界面可以做成繁体中文或日文。

这里不提供任何游戏文件。安装包要用自己的原版文件生成，做法见第二部分。

## 一、安装和游玩

### 安装

- 安卓 7 或更新的 64 位手机，或者能装 64 位 ARM 应用的模拟器（MuMu 12 测过）。留出 4 GB 左右的空间。
- 装着以前生成的单机版时直接覆盖安装，存档会保留。
- 装着原版时要先卸载。覆盖单机版时提示签名冲突、装不上，先按下面「换手机、重装之前」导出存档，再卸载。
- 安装包约 1.6 GB，不需要另外的 OBB 或数据文件。

### 第一次打开

1. 系统询问存储权限时选允许，不允许进不了游戏。
2. 第一次启动要准备数据，登录画面会比平时晚十几秒出来。
3. 填用户名和密码登录。用户名 4 到 20 位（字母、数字、`_`、`-`），密码 4 到 64 位。没用过的用户名会新建账号。账号只存在这台设备上，一个账号一份存档。

游戏运行时通知栏有一条常驻通知，那是应用里的服务器。关掉游戏它就消失。

### 管理页

点游戏里带星星的蓝色圆点打开。圆点可以拖动，点小窗外面关闭。

- 选开放原版哪一期的卡池和活动，或者自己挑。卡池改动重新登录后生效。
- 备份和恢复存档，重设密码，改用户名。

### 换手机、重装之前

存档在应用里，卸载会一起删掉。

1. 点圆点，拉到最下面，点「在浏览器里导出 / 导入存档」。
2. 在打开的浏览器页面里，先在「账号」里选好用户名，再点「导出这个账号的存档」，把下载到的文件收好。有几个账号就各导出一次。
3. 新装好后用同样的用户名登录一次，再打开同一个页面，选好账号，点「导入存档到这个账号」，选那个文件。
4. 回到游戏，重新登录。

### 游玩提示

- 充值页的商品点一下直接获得，不花钱。
- 任务面板的「前往」把人送进城，城里却没有标记时，回世界地图找这个任务的标记，从那里进。
- 后期章节的敌人魔法伤害很高。打不过先提高角色等级，再给队伍换上加魔法防御（ADF）的防具和饰品。
- 战斗中退出，下次登录可以选择接着打。

### 出问题时

| 现象 | 处理 |
|---|---|
| 提示要存储权限 | 在系统设置里给游戏存储权限，重开游戏 |
| 登录画面连不上服务器 | 等十几秒再试；还不行就完全关掉游戏重开 |
| 加载时游戏自己退出 | 重开游戏；在模拟器上每次都这样就重启模拟器 |
| 浏览器里的管理页打不开 | 游戏要开着，先切回游戏再切到浏览器 |

## 二、自己生成安装包

在 Windows 10 / 11 上做，约需 10 GB 空闲空间，其中系统盘（临时文件在那里）要有 5 GB。

| 要准备的东西 | 说明 |
|---|---|
| Python 3.12 或更新 | 安装时勾选 “Add python.exe to PATH” |
| Java 17 或更新 | |
| 日服原版 APK | `brcmjp-1.1.52.360.apk` |
| 日服 OBB | `main.360.com.userjoy.brcmjp.obb` |
| 日服下载缓存 | 停服前装过游戏的设备上的 `Android/data/com.userjoy.brcmjp/files` 整个目录，里面要有 `design`、`holder`、`ngui` |
| 台服 OBB（做繁中版才要） | 台服 2.0.8 的 `main.201.com.userjoy.brcm.obb`，繁中文本和图片从这里取 |

文件放哪都行，路径里尽量不要有空格。下面假设在 `D:\brcm\`。在仓库根目录打开命令行：

```
python -m venv .venv
.venv\Scripts\python -m pip install UnityPy==1.25.4
.venv\Scripts\python tools\jp_mobile\build_all.py --cache D:\brcm\files --obb D:\brcm\main.360.com.userjoy.brcmjp.obb --apk D:\brcm\brcmjp-1.1.52.360.apk --tw-obb D:\brcm\main.201.com.userjoy.brcm.obb
```

- 不加 `--tw-obb` 就是日文版。
- 第一次运行会联网：从手游 wiki 下载卡池一览和横幅图，再下载改包工具和装进应用的 Python。
- 中途失败时，处理完原因，在同一条命令后面加上它提示的 `--from <步骤>` 接着做。没有提示时，步骤名看最后一行 `[n/12]` 后面的词。

安装包在 `tools\jp_mobile\data\build\`，名字是 `brcmjp-local-zh.apk` 或 `brcmjp-local-jp.apk`。

### 开发时让服务器跑在电脑上

生成时加 `--host 10.0.2.2`（MuMu 里看到的电脑地址），客户端就连电脑上的服务器，改了代码重启服务器就生效，不用重新装包。这种包的名字多一个 `-host`，里面没有 OBB，要自己放到模拟器的 `/sdcard/Android/obb/com.userjoy.brcmjp/`，第一次进游戏会从电脑下载一百多 MB。

```
.venv\Scripts\python tools\jp_mobile\run_servers.py            启动，窗口留着
.venv\Scripts\python tools\jp_mobile\run_servers.py --status   看端口是不是在听
.venv\Scripts\python tools\jp_mobile\run_servers.py --stop     停掉
```

管理页在 <http://127.0.0.1:22711/>，第一个账号的存档是 `tools\jp_mobile\legacy\save_state.json`，其他账号的在 `tools\jp_mobile\data\saves\`，账号表是 `tools\jp_mobile\data\accounts.json`。日志在 `tools\jp_mobile\logs\`，设置在 `tools\jp_mobile\config\server.json`（改完要重启服务器）。
