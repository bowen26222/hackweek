# Life in Hust · 活在华科大

把华中科技大学主校区的课表放到三维地图上。早上打开地图，就能看到今天还要去哪些楼；课前 20 分钟，楼顶气泡变成倒计时。临时约的自习可以自己选点，到了饭点再看附近食堂和同学的点评。

**[打开正式版](https://www.bowen26223.top:28443/)** · **[下载 Android 直装包](https://www.bowen26223.top:28443/apk)** · [实现说明](src/README.md) · [产品需求 PRD](product/README.md)

![华中科技大学主校区三维模型鸟瞰图](product/hust-campus-preview.png)

## 先选一种体验方式

| 目的 | 入口 | 需要什么 |
| --- | --- | --- |
| 直接看地图、查楼、添加日程 | 上方正式版或 Android 8.0 及以上直装包 | 游客即可。网页首次加载约 123 MiB 的模型，APK 已内置模型 |
| 评审演示：切换时间、课表、地点 | 按下文运行本地试用版 | 有虚构课表，不需要冰岩账号、API Key 或真实 GPS |
| 使用自己的课表 | 正式版 → 个人中心 → 导入课表 | 首次导入前在 Hustoday 同步并授权读取；下次打开自动恢复，只有更新课表才需再次访问平台 |
| 给多人使用 | 按下文部署正式 Web 包 | Node.js、独立的数据目录和 HTTPS 域名 |

## 从源码启动

使用 **Node.js 24、npm、Git** 和支持 WebGL 2 的现代浏览器。以下命令从同一个终端依次执行。仅在选择本地生成模型时需要 Python。

### 1. 克隆仓库并准备模型

```sh
git clone https://github.com/bowen26222/hackweek.git
cd hackweek
curl -fL --retry 2 https://www.bowen26223.top:28443/static/hust-campus.glb -o product/hust-campus.glb
```

Windows PowerShell 请用 `curl.exe`。GLB 大于 GitHub 普通文件的 100 MiB 上限，未放入 Git。下载后可用 `shasum -a 256 product/hust-campus.glb`（macOS）或 `Get-FileHash product/hust-campus.glb`（PowerShell）核验：

```text
fe7f62a8023c175fe1763fc0d48246f516983333ecbd2913ad3a1bbf38abe197
```

**若无法访问演示站，或希望自行建模**，跳过下载，使用仓库内的地图、高程和楼栋快照。建议在 Python 3.11–3.13 虚拟环境中运行，生成结果写到相同位置：

```sh
python -m pip install numpy Pillow "shapely>=2.1" opencv-python-headless
python src/build_east_campus.py product/hust-campus-source.osm.gz product/hust-campus.glb
```

### 2. 构建并运行试用版

```sh
cd client
npm ci --legacy-peer-deps
npm run build
npm start
```

打开 **http://127.0.0.1:8766/**。若端口已占用，改用 `npm start -- --port 8770`。不要双击 `index.html`，页面需要通过 HTTP 加载模型、课程索引和接口。

### 3. 两分钟验收

1. 选择「林同学 → 完整的一天」。把调试时钟依次拖到 **07:39、07:40、08:00、09:35**，观察东九楼高等数学从显示开始时间、倒计时、上课中到撤下。已结束的课仍留在时间线。
2. 从地图下方「地标近景」选择韵苑网球场，再用「全景复位」返回。点「建筑图鉴」搜索校史馆，查看用途和资料来源。
3. 在「个人中心 → 添加日程」用地图选点。拖到 **12:00**，打开餐饮推荐；到 **13:30** 推荐消失，时间线不会多出一条午餐。

更多场景见 [试用指南](client/TESTING.md)。正式版没有演示账号、模拟时钟和虚拟定位。

## 部署正式 Web 版

以下命令从 `client/` 执行，沿用上面的依赖和模型：

```sh
npm run build:release
node dist/build/release/serve.mjs --community --port 8767
```

先打开 http://127.0.0.1:8767/ 验证。构建还会输出 `release/life-in-hust-web-release.zip`（相对仓库根目录）。将它完整解压到服务器，在解压后的 `serve.mjs` 所在目录启动即可，无需在服务器上安装前端依赖。

### HTTPS 与持久化

下面以 Linux / macOS 和 Caddy 为例。将 `campus.example.org` 替换为实际域名；非标准端口须同时写入 `--origin` 和代理站点地址。Node 进程只监听回环地址。

```sh
export CAMPUS_SOCIAL_DIR="$HOME/.local/share/life-in-hust"
node serve.mjs --community --host 127.0.0.1 --port 8767 --origin https://campus.example.org
```

```caddyfile
campus.example.org {
    reverse_proxy 127.0.0.1:8767
}
```

- 代理保留原始 `Host` 和 `Origin`，将网页与 `/api/social/` 放在同一来源，不缓存账户和课表响应。不要把解压目录直接作为公开文件目录。通过正式域名打开首页，确认地图可用，访问 `/api/social/feed` 应返回 JSON。
- `CAMPUS_SOCIAL_DIR` 必须在站点目录之外，并允许服务进程读写。首次请求会创建 SQLite 数据库。更换版本时保留数据目录，备份时停服复制整个目录或使用 SQLite 在线备份。
- 该库含个人课表、日程、显示设置及留言图文、点赞和收藏。仅允许服务账号访问，备份同样按私人数据保护。Web 和 Android 要共享账号数据，必须连接同一服务和数据目录。旧版未保存的课表需在升级后导入一次。
- `--community` 禁用主机个人 CLI 和 API Key 代理。比赛演示使用公开设备客户端标识；独立运营前请向[冰岩开放平台](https://open.bingyan.net/)申请应用，设置服务端环境变量 `BINGYAN_SOCIAL_CLIENT_ID`。不要将个人密钥写入前端、APK 或仓库。
- 手机定位要求 HTTPS 和系统权限。未授权仍能看图、查课和添加日程。没有云端课表时可先用试用版，不需要借用他人账号。

## 留言管理

在解压后的 Web 目录中，用与主服务相同的 `CAMPUS_SOCIAL_DIR` 运行 `node admin.mjs`，本机打开 `http://127.0.0.1:8770/`。需要远程管理时先执行 `ssh -N -L 127.0.0.1:8770:127.0.0.1:8770 用户名@服务器`，再打开同一地址。管理权限依赖服务器本机或 SSH 登录；仅在受信任的独占设备上运行，不要把管理端口放进公网反向代理。

既有留言和餐饮点评、随包首次导入的图文均按普通内容处理，保留署名、发布时间和互动。只有之后从后台新发的内容才是管理员帖。管理员可复核、上下架普通内容，编辑和删除管理员帖。升级前备份 SQLite。审核针对文字，图片需人工复核；被隐藏的内容不出现在用户历史、餐饮列表、地图和图片接口中。

## Android 直装包
`client/` 下执行 `npm run build:apk`，会先构建正式 Web 资源，再输出 `release/Life-in-Hust.apk`。需要 JDK 17、Android SDK Platform 36 与 Build Tools 36.0.0；确保 JDK 命令在 `PATH` 中，可通过 `ANDROID_HOME` 指定 SDK。

自建服务器时先修改 [CampusActivity.java](client/android/src/CampusActivity.java) 的 `ORIGIN`，与上述 HTTPS 来源完全一致。首次打包会在当前用户的 `.android/life-in-hust/` 下生成签名材料。请离线备份，不要提交；后续覆盖安装必须使用同一签名并递增 [versionCode](client/src/manifest.json)。

## 仓库导航

| 路径 | 内容 |
| --- | --- |
| [src/](src/README.md) | 地形、路网、建筑、课程与三维模型生成代码；实现说明和重建步骤 |
| [client/](client/) | uni-app / Vue 3 客户端、Node.js 服务、Android 容器和打包脚本 |
| [product/](product/README.md) | 产品需求、地图数据与许可清单、独立模型查看器 |
| [tests/](tests/) · [client/tests/](client/tests/) | 地图几何、时间边界、地点匹配、授权及社区功能测试 |

地图基于 [© OpenStreetMap contributors · ODbL](https://www.openstreetmap.org/copyright) 等公开资料，详见[数据来源与精度边界](src/README.md#数据来源与精度边界)。本项目为 Hackweek 作品，不是校方导航或选课系统。
