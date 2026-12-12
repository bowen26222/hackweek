# Life in Hust · 实现说明

[部署与体验](../README.md) · [产品需求](../product/README.md) · [客户端源码](../client/src/) · [服务端源码](../client/server/)

以一节「08:00，东九楼 D101」为例：排课接口返回的是教室文本，地图认识的是三维坐标。中间用稳定的地点 ID 连接两者。课程解析器把「东九楼 D101」匹配到 `east9`，保留原始教室文本；渲染层从地点目录读取东九楼锚点，在楼顶放置气泡。修改提醒时间不需要重建地图，调整楼宇模型也不需要重写课表。

## 1. 系统如何串起来

```mermaid
flowchart TD
  A[地图、高程、公开楼栋与课程快照] --> B[Python 建模]
  B --> C[GLB 场景与可点击对象]
  B --> D[地点目录、校界与地形网格]
  C --> E[打包时提取餐饮点与建筑外墙]
  D --> E
  F[Hustoday 个人课表] --> G[Node.js 授权与数据服务]
  G --> H[按日期组织的行程]
  I[自建日程] --> H
  H --> J[地点匹配与北京时间状态计算]
  D --> J
  J --> K[全天时间线]
  J --> L[Vue 三维地图与气泡]
  C --> L
  E --> M[留言地点匹配、餐饮与附近推荐]
  M --> L
  N[Android 或浏览器定位] --> O[校界判定与地形投影]
  D --> O
  O --> L
```

`src/` 是离线建模与数据处理代码。浏览器、Node 服务和 Android 工程分别位于 `client/src/`、`client/server/` 和 `client/android/`。线上用户不会在手机上运行 Python，也不需要在打开地图时向第三方地图服务重新请求全部建筑。

## 2. 三维校园如何生成

### 从平面数据到连续地表

1. [campus_site.py](campus_site.py) 定义主校区取景范围和局部坐标。以 WGS84 经度 `114.4254`、纬度 `30.51705` 为原点，单位为米，X 向东、Y 向上、负 Z 向北。取景框包含周边街区，不等于校园边界。
2. [campus_terrain.py](campus_terrain.py) 读取高程和辅助地表快照，减弱树冠、屋顶对坡度的影响。地表按网格三角形插值；道路、岸线与建筑落地共用地形参考，避免各自采用不同的地面高度。
3. [east_campus_geometry.py](east_campus_geometry.py) 把地图要素组装成场景。文件名沿用东区原型，当前输入覆盖东西两区及周边。普通建筑按轮廓和楼层生成，桥梁、校门、游泳馆等由独立模块构建。
4. [build_east_campus.py](build_east_campus.py) 合并几何、材质与元数据，写出 GLB。[campus_daylight.py](campus_daylight.py) 提供固定日照与明暗贴图；界面时钟只改变提醒，不模拟太阳轨迹。

| 需要修改的内容 | 入口 |
| --- | --- |
| 外部建筑轮廓对齐、楼名与用途 | [campus_independent_buildings.py](campus_independent_buildings.py)、[campus_features.py](campus_features.py) |
| 道路、桥面、桥台和步道 | [campus_roads.py](campus_roads.py)、[campus_bridges.py](campus_bridges.py) |
| 校门、游泳馆和光谷体育馆 | [campus_gates.py](campus_gates.py)、[campus_natatorium.py](campus_natatorium.py)、[campus_arena.py](campus_arena.py) |
| 体育场地、商铺分区、轮廓着色 | [campus_sports.py](campus_sports.py)、[campus_tenants.py](campus_tenants.py)、[campus_outlines.py](campus_outlines.py) |
| 表面材质、静态预览 | [campus_materials.py](campus_materials.py)、[render_east_campus.py](render_east_campus.py) |

### 为什么合并网格后还能点击具体商户

模型将建筑资料写入场景 `extras.atlasFeatures`，在合并后的网格图元中记录顶点归属区间 `atlasRuns`。[atlas-inspector.js](../product/atlas-inspector.js) 根据点击命中的三角形查找归属，避免按最近中心点把空地、相邻楼或共墙铺位误认为同一对象。只有可核实的命名对象进入图鉴。

楼栋描边和当天气泡分别维护。模型保存轮廓 ID 和色板，页面按公开课程和整段导入课表更新教学场所颜色；同一栋楼作为上课地点时使用蓝色，不叠一圈黑边。切换当天的提醒或结束一节课不改变其教学属性。

### 重建模型与索引

从仓库根目录执行。下面的命令**会更新**模型、地点目录、客户端高度网格和预览图。仅需要运行应用时，按[部署指南](../README.md)下载 GLB 即可。

```sh
python -m pip install numpy Pillow "shapely>=2.1" opencv-python-headless
python src/campus_daylight.py product/campus-daylight.hdr
python src/build_east_campus.py product/hust-campus-source.osm.gz product/hust-campus.glb --catalog client/src/static/data/catalog.json --location-grid client/src/atlas/campus-terrain.ts
python src/render_east_campus.py product/hust-campus.glb product/hust-campus-preview.png
```

保留 `product/` 中的高程、地表、建筑和课程快照，以及 [公开课程检索结果](../release/hust-bingyan-courses.json)。模型生成时会使用这些数据识别上课场所。若要从校方 Excel 重新整理排课，另装 `openpyxl`，从[本科生院通知](https://ugs.hust.edu.cn/info/1151/7531.htm)取得对应学期文件后运行 `python src/campus_courses.py official --workbook 课表.xlsx`。重新抓取高程时另需 `tifffile`。

[package-web.mjs](../client/scripts/package-web.mjs) 打包时调用 [dining-places.mjs](../client/scripts/dining-places.mjs) 和 [post-places.mjs](../client/scripts/post-places.mjs)，从本次 GLB 提取餐饮对象和外墙，更新发布目录的 `catalog.json` 和 `post-places.json`。重建后要重新打包，避免旧地点索引配新模型。

## 3. 时间线与气泡共用一份行程

入口 [today/index.vue](../client/src/pages/today/index.vue) 调用 [useAgenda.ts](../client/src/atlas/useAgenda.ts)。数据层负责日期、导入、用户切换和个人日程；[domain.ts](../client/src/atlas/domain.ts) 的 `projectDay` 根据单日记录、北京时间和地点目录生成 `rows` 与 `bubbles`。前者保留全天记录，后者只包含当前有必要显示的地点。

- **导入。** [sources.ts](../client/src/atlas/sources.ts) 校验日期是否重复、越界或缺失。缺少起止时间的记录计入跳过数量，不猜测节次。公开查课结果不参与个人日程合并。
- **匹配。** 显式地点或日程选点优先。文本经过全半角、空白和大小写规范化，允许楼名后接教室编号、球场后接场号。仅有「网球 三」不能推断上课球场。同济等校区和无法识别的地点分别标为 `outside`、`unknown`。
- **时间。** 课程从当天开始展示，自建日程和其他活动从开始前 20 分钟展示。到结束分钟从气泡移除。同楼事项合并，上课中的排在最前。切回前台重新读取时间，不补播旧提醒。
- **布局。** [CampusMap.vue](../client/src/components/CampusMap.vue) 将世界坐标绑定到 `model-viewer` 热点，按相机和容器变化重新投影；[pin-layout.ts](../client/src/atlas/pin-layout.ts) 调整标签位置，连线仍指向原锚点。

## 4. 登录、定位与校园留言

**授权分两步。** [bingyan-login.mjs](../client/server/bingyan-login.mjs) 核验平台身份，以签发方和账号标识关联账号，而非昵称。站点会话有效期为 7 天；首次导入和主动更新需要同一账号的 `schedule:self:read` 权限。读取凭据只在服务进程内保留，最长 1 小时。凭据到期或服务重启不影响浏览已导入的课表。

**账号恢复。** 登录后通过 `/api/social/schedule/saved` 读取 SQLite 中的最近一次成功导入，校验会话与请求方标识，不访问上游。导入时先校验连续日期和课程数据，再以版本号防止并发请求覆盖新结果或恢复已清空的课表。自建日程和地图显示设置独立保存。退出或切换账号清空当前视图；主动清除只删除该账号的课表。

**三个位置有不同用途。** [campus-geo.ts](../client/src/atlas/campus-geo.ts) 用与模型相同的投影和三角插值计算蓝点高度，并按校界多边形排除校外位置。[planner.ts](../client/src/atlas/planner.ts) 记录个人日程选点，不改设备位置。[post-location.ts](../client/server/post-location.ts) 对 40 米以内的读数使用 5 米网格，按建筑外墙 15 米匹配。精度超过 40 米至 200 米时，仅当定位误差圈和取整后误差圈均在校内，才允许发布 50 米网格的附近地点，不吸附到建筑。设备坐标不能作为本人到场的证明。

**留言与推荐。** [social.mjs](../client/server/social.mjs) 统一保存管理员和用户留言、点赞、收藏和图像。普通帖公开七天，作者和收藏者的地图长期可见，点赞历史不延长公开期。餐饮点评长期保留，支持按时间或赞数排序。服务端按北京时间当天有效赞数取前三，[客户端](../client/src/atlas/recommendations.ts) 在设备端按距离加权随机选择另外三条，无定位时补最新三条。

**审核。** [moderation.mjs](../client/server/moderation.mjs) 先规范化并匹配违禁词，再以小规模人工标注的中文短句训练字符 n-gram 多分类逻辑回归。仅审核文本，不发送给第三方，不进行图像语义识别。分类器可能误判或漏判，[管理员后台](../client/server/admin.mjs) 可复核和下架。审核隐藏对推荐、图片、历史和互动同时生效。

**饭点只推荐一家。** [dining.ts](../client/src/atlas/dining.ts) 按餐次过滤本人帖子、差评、停业提示和不符合当前餐次的内容，先按地点去重，缺少合适点评时使用管理员发布的餐饮留言。推荐不产生新的待办事项。

## 5. 构建和验证

- [serve.mjs](../client/server/serve.mjs) 同源提供静态文件和接口。社区模式关闭本机个人凭据通道，只允许用户授权访问本人数据。正式构建从前端移除调试分支，并在打包时检查样例数据和调试入口。
- [CampusActivity.java](../client/android/src/CampusActivity.java) 使用 Android WebView 载入包内网页和 GLB，接口仍经正式 HTTPS 来源请求。定位按需申请系统权限；图片由系统文件选择器提供，授权页交给外部浏览器。离线能看模型，不等于能离线登录或发帖。

安装上述依赖、准备好模型并在 `client/` 安装 npm 依赖后，从仓库根目录执行：

```sh
python -m unittest discover -s tests -p "test_atlas_release.py"
cd client
npm run check
npm run test:agenda
```

模型测试核对实际导出的三角形、建筑归属和课程锚点。客户端测试覆盖时间边界、定位误差、课表导入、留言权限与餐饮推荐。相机手势、系统授权和移动端界面另按[试用指南](../client/TESTING.md)验收。

## 数据来源与精度边界

- [© OpenStreetMap contributors · ODbL](https://www.openstreetmap.org/copyright)：[地图摘录及范围](../product/hust-campus-map-source.json)。建筑补充数据来自 [Overture Maps](https://docs.overturemaps.org/guides/buildings/) 和 [Qian Shi 等的东亚建筑数据](https://doi.org/10.5281/zenodo.8174931)，见[建筑几何与许可](../product/hust-campus-building-geometry-source.json)。
- [Copernicus GLO-30](../product/hust-campus-dem-source.json) 与 [Sentinel、Mapzen、USGS 等数据](../product/hust-campus-survey-source.json)用于校园级地形和地表参考。网格细化不会提高原始测量精度。楼高、铺位、桥台和未实测的构件为示意，不能作为测绘或无障碍导航依据。
- [楼栋资料索引](../product/hust-building-directory.json)、[东区资料](../product/hust-east-academics.json)、[西区资料](../product/hust-west-academics.json)和[课程资料](../product/hust-course-venues.json)保留来源。查课快照不是全校实时开课总表。导入图文保留文字署名，原始出处仅在构建数据中保存；第三方资料及 [model-viewer](../product/vendor/model-viewer-LICENSE.txt) 适用各自的授权条款。
