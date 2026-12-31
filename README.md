# 暁の軌跡モバイル 离线版

让已经停服的日服手游（`com.userjoy.brcmjp` 1.1.52）单机运行。服务器装在游戏应用里，打开游戏就能玩，不用联网，也不用电脑。带自动更新的安装包每次启动会查一次更新，没有网络时跳过。界面可以做成繁体中文或日文。

这里不提供任何游戏文件。安装包要用自己的原版文件生成，做法见第二部分。

## 一、安装和游玩

### 安装

- 安卓 7 或更新的 64 位手机，或者能装 64 位 ARM 应用的模拟器（MuMu 12 测过）。留出 4 GB 左右的空间。
- 装着以前生成的单机版时直接覆盖安装，存档会保留。
- 装着原版时要先卸载。覆盖单机版时提示签名冲突、装不上，先按下面「换手机、重装之前」导出存档，再卸载。
- 安装包约 1.7 GB，不需要另外的 OBB 或数据文件。

### 第一次打开

1. 系统询问存储权限时选允许，不允许进不了游戏。
2. 第一次启动要准备数据，登录画面会比平时晚十几秒出来。
3. 在登录画面点带星星的蓝色圆点，在「账号」页注册。用户名 4 到 20 位（字母、数字、`_`、`-`），密码 4 到 30 位（字母、数字）。账号只存在这台设备上，一个账号一份存档。
4. 关掉小窗，用注册的用户名和密码登录。

游戏运行时通知栏有一条常驻通知，那是应用里的服务器。关掉游戏它就消失。

### 管理页

点游戏里带星星的蓝色圆点打开。圆点可以拖动，点小窗外面关闭。

- 选开放原版哪一期的卡池和活动，或者自己挑。卡池改动重新登录后生效。
- 注册账号，查看这台设备上的账号，重设密码，改用户名。
- 备份和恢复存档。

### 换手机、重装之前

存档在应用里，卸载会一起删掉。

1. 点圆点，拉到最下面，点「在浏览器里导出 / 导入存档」。
2. 在打开的浏览器页面里，拉到最下面的「存档和服务器」，在「账号」下拉框里选好用户名，再点「导出这个账号的存档」，把下载到的文件收好。有几个账号就各导出一次。
3. 新装好后先注册账号，再打开同一个页面，在同一处选好账号，点「导入存档到这个账号」，选那个文件。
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
| 提示账号不存在或密码错误 | 点圆点，在「账号」页看用户名对不对；没有账号就注册，忘了密码就重设 |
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

文件放哪都行，路径里尽量不要有空格。下面假设在 `D:\brcm\`。在 `tools\jp_mobile` 目录打开命令行，后面的命令都在这里运行：

```
python -m venv .venv
.venv\Scripts\python -m pip install UnityPy==1.25.4
.venv\Scripts\python build_all.py --cache D:\brcm\files --obb D:\brcm\main.360.com.userjoy.brcmjp.obb --apk D:\brcm\brcmjp-1.1.52.360.apk --tw-obb D:\brcm\main.201.com.userjoy.brcm.obb
```

- 不加 `--tw-obb` 就是日文版。
- 加 `--pc <PC 版 1.9.6 的 AssetBundles 目录>` 会补上手游没有的主线结局（921–932、981–986）和 PC 版后期的活动（季节剧情 6 期、ナハトの奮闘記 Vol.11 以后等；战斗关的敌人编组是自定的），活动在管理页里开放；After/Future 在主线最终话完成后自动开放。
- 第一次运行会联网：从手游 wiki 下载卡池一览和横幅图，再下载改包工具和装进应用的 Python。
- 中途失败时，处理完原因，在同一条命令后面加上它提示的 `--from <步骤>` 接着做。没有提示时，步骤名看最后一行方括号后面的词。

安装包在 `data\build\`，名字是 `brcmjp-local-zh.apk` 或 `brcmjp-local-jp.apk`。

### 发布更新

更新包放在任何能直接下载文件的 https 地址上，如 Cloudflare R2 的公开存储桶。玩家下次打开游戏时自动下载，存档不受影响；改到游戏资源时会出现游戏自带的下载画面。一次没下完时，下次启动接着下。更新后服务器启动不了会自动退回上一个能用的版本。

1. 生成一次签名密钥。`private.json` 只留在自己电脑上，不要上传，另外备份一份：丢了就再也不能给已经发出去的安装包发更新。

   ```
   .venv\Scripts\python make_update.py key --url https://<发布地址> --version 1.0.0 --out D:\brcm\update
   ```

2. 生成一次安装包签名密钥，密码用字母和数字，至少 6 位。`keytool` 随 Java 一起装，提示找不到时写 Java 安装目录里 `bin\keytool.exe` 的完整路径。再用记事本新建 `D:\brcm\update\release.txt`，只写这个密码，编码选 UTF-8：

   ```
   keytool -genkeypair -keystore D:\brcm\update\release.jks -alias release -keyalg RSA -keysize 4096 -validity 20000 -dname "CN=release" -storepass <密码> -keypass <密码>
   ```

   `release.jks` 和 `release.txt` 也只留在自己电脑上并备份：丢了以后，新安装包就不能覆盖安装，玩家要先导出存档（见「换手机、重装之前」）再卸载重装。以前用别的密钥签的安装包也一样。
3. 用上面的 `build_all.py` 命令加 `--update D:\brcm\update\update.json --keystore D:\brcm\update\release.jks` 生成安装包。每个发出去的安装包都复制一份到别的目录留着，以后的更新包要和它比较。`data\build` 里的同名文件下次生成时会被覆盖。生成时会读写 `update.json` 旁边的 `versions.json`，给发布过更新的资源包接着编号，所以 `update.json` 要留在这个目录里用；`versions.json` 丢了的话，更新过的玩家装上新安装包后看到的还是旧内容。
4. 改了代码或数据之后，先用 `build_all.py` 重新生成数据（这次去掉 `--apk`、`--update` 和 `--keystore`，只生成数据），再打更新包。`--number` 每次加一：

   ```
   .venv\Scripts\python make_update.py pack --apk <发出去的安装包> --cache D:\brcm\files --key D:\brcm\update\private.json --out D:\brcm\update --number 1
   ```

   日文版再加 `--lang jp`。发过几个安装包时，每个还要支持的都各打一次，`--out` 用同一个目录。

5. 把 `D:\brcm\update` 里新的 `update-….zip` 传到发布地址，传完再传 `index.json`。`index.json` 和 `versions.json` 在本地都要留着，下次打包要接着用。

更新包里只有和安装包不同的部分。有整份的资源、图片或数据时会停下来列出文件名，确认不是原游戏的内容再加 `--whole`。

有些改动更新包带不了，要换安装包：客户端程序、`apk_inject_java`、`app_boot.py`、`local_server.py`、`updater.py`。更新包太大时也可以换：

1. 定新的版本号，运行 `make_update.py key --version 1.1.0`，其余参数不变。版本号是三段数字：大改动加第一段，新功能加第二段，小修正加第三段，前面的加一时后面归零。
2. 按上面第 3 步，用同一个 `--keystore` 生成新安装包，传到能下载的地址。
3. 登记新安装包，再把 `index.json` 传到发布地址：

   ```
   .venv\Scripts\python make_update.py apk --version 1.1.0 --apk-url <下载地址> --note "<说明>" --key D:\brcm\update\private.json --out D:\brcm\update
   ```

版本更旧的安装包启动时会提示有新版本和它的版本号，点「下载」用浏览器打开下载地址。下载完直接覆盖安装，存档会保留。

### 开发时让服务器跑在电脑上

生成时加 `--host 10.0.2.2`（MuMu 里看到的电脑地址），客户端就连电脑上的服务器，改了代码重启服务器就生效，不用重新装包。这种包的名字多一个 `-host`，里面没有 OBB，要自己放到模拟器的 `/sdcard/Android/obb/com.userjoy.brcmjp/`，第一次进游戏会从电脑下载一百多 MB。

```
.venv\Scripts\python run_servers.py            启动，窗口留着
.venv\Scripts\python run_servers.py --status   看端口是不是在听
.venv\Scripts\python run_servers.py --stop     停掉
```

管理页在 <http://127.0.0.1:22711/>，存档在 `data\saves\`（文件名是账号编号），每天第一次登录自动留一份备份在 `data\backups\`，账号表是 `data\accounts.json`。不要装回旧版本：旧版读不到新版的进度，两边会各存各的。日志在 `logs\`，设置在 `config\server.json`（改完要重启服务器）。

## 三、说明

非商业的爱好者项目，和日本 Falcom、USERJOY 没有关系。游戏的名称、图像、文本和音乐归各自的权利人所有。

第一版由 ywx530103141 的日服 PC 版离线服务器改成，后来按手游重写。

代码保留所有权利，许可证以后再定。
