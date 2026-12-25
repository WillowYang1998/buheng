# 步衡 · Buheng-StrideBalance

> 本地运行的 AI 跑步教练工作台：7 天微周期（路跑 / 越野）+ 力量训练 + 身体状态 + 经期阶段联动 + 轨迹与地图。

步衡是一套**单机运行的个人训练管理工具**。它从佳明中国 Personal API 只读同步活动、轨迹与身体状态，结合本地规则与大模型生成每周训练计划，并支持导出 Garmin `.fit` 课程文件。项目不包含后端服务，也不向任何第三方上传个人数据。

- 仓库：`WillowYang1998/Buheng-StrideBalance`
- 作者：WillowYang1998
- 运行方式：Windows 本地服务（`127.0.0.1:8766`）+ 浏览器访问；核心服务零第三方依赖（仅 Python 标准库），轨迹图导出需可选依赖

---

## 目录

- [功能特性](#功能特性)
- [隐私与数据安全](#隐私与数据安全)
- [快速开始（首次使用指南）](#快速开始首次使用指南)
- [凭证申请与安全保存](#凭证申请与安全保存)
- [日常使用](#日常使用)
- [目录结构](#目录结构)
- [常见问题](#常见问题)
- [贡献](#贡献)
- [许可证](#许可证)

---

## 功能特性

| 模块 | 说明 |
|---|---|
| 常规训练 | 按 7 天微周期生成课表，支持调整训练天数、队训/休息规则；可指定自然周（ISO 周次）生成该周计划 |
| 目标训练 | 读取目标原文（距离 / 目标成绩 / 日期），评估目标配速难度并按周给出配速任务；跨多个 Cycle 分阶段，支持按周查阅（上一周 / 下一周 / 回到本周）、断档续接与「保存为当周计划」 |
| 历史计划 | 按 ISO 周归档与回看（月历 / 4 列周卡片），支持「回到计划」加载历史周课表、周总结与「删除本周计划」 |
| 经期记录 | 经期/卵泡/排卵/黄体四阶段环与月历，阶段自动进入计划生成上下文 |
| 身体基础 | 静息心率、睡眠时长与分期示意、醒后身体电量峰值（近 28 天 / 上一月 / 年度总览）；Karvonen 心率区间；RPE 配速校准；跑鞋档案 |
| 训练总览 | 活动统计、路跑/越野双阈值拆分、配速基准与 Markdown 编译排版 |
| 轨迹与地图 | 在线天地图（服务端代理）/ 离线路网，等高线叠加、高程着色、轨迹分组与导出；离线轨迹 SVG 随主题切换重着色 |
| 导出佳明课程 | 将当前课表导出为 Garmin `.fit` 训练课程文件与 ZIP |
| 主题切换 | 三套基于人民币配色整合的主题（含计划项目徽章语义色），右上角一键切换并持久化 |
| 周总结 & 状态联动 | 周总结里的酸痛/不适描述自动同步到 RPE 页，并在生成 / 重排计划时作为个人状态参考；身体状态评分参与目标计划生成 |

---

## 隐私与数据安全

**本项目按「完全本地运行、个人数据不入库、不共享、不上传」设计。** 请在使用前了解以下边界：

1. **所有个人数据只留在你自己的电脑上**
   - 活动、轨迹、身体状态、经期、计划、比赛、RPE、跑鞋等数据全部写入本机 `data/` 目录。
   - `data/` 已通过 `.gitignore` 排除，**不会随本仓库分发，也不会被提交到 GitHub**。
   - 本仓库随附的 `data_sample/` 与首次启动写入的 `data/` 均为**合成示例数据**，不含发布者或任何真实用户的个人信息、轨迹或生理记录。

2. **所有 API Key / Token 均需自行申请，且只保存在本项目目录内（不读用户目录、不跨项目共享）**
   - 佳明 Personal API Key：项目目录内 `config\garmin\connect-personal-api-key`
   - 天地图 tk：项目目录内 `config\tianditu-tk`
   - AI 模型服务配置（本地 Ollama / LM Studio 无需 Key）：`config.json`（已由 `.gitignore` 排除；仓库只提供 `config.example.json` 空模板）
   - 上述路径**全部已被 `.gitignore` 排除（`config/` 与 `config.json`）**，仅存在于你本机该项目的目录内；服务端仅在本机 `127.0.0.1` 代理请求，凭证不进入浏览器代码、不写日志、不向本项目作者或第三方回传。

3. **网络请求的边界**
   - 使用在线底图时，浏览器只访问本机 `127.0.0.1:8766`，由本机服务向天地图瓦片服务器代理请求；等高线 DEM 来自公开 Terrain Tiles。
   - 点「同步手表」时，本机服务会向佳明中国 Personal API 只读拉取你自己的账户数据；点「生成本周计划」时，本机服务会向你配置的 AI 服务发送训练上下文（年龄、心率区间、配速、近期训练统计等）。若选择本地 Ollama / LM Studio，该请求只发往 `127.0.0.1`，完全不出本机。**请仅使用自己申请并信任的账号与服务端点。** 不使用这些功能时，可完全离线浏览示例与本地数据。

---

## 快速开始（首次使用指南）

### 1. 环境要求

- Windows 10/11
- Python 3.10 或更高版本（安装时勾选「Add Python to PATH」；若本机装有 WorkBuddy，其内置 Python 也会被自动识别）
- 现代浏览器（Edge / Chrome）
- （可选）`pip install -r requirements-optional.txt`：仅在需要把 FIT 活动导出 / 同步为 GPX、SVG 轨迹图时安装 `fitparse`、`gpxpy`；不安装不影响计划生成、手表同步、地图浏览、导出 `.fit` 课程等其余功能

### 2. 获取代码

在 GitHub 仓库页面点 **Code → Download ZIP** 解压；或安装 [Git for Windows](https://git-scm.com/download/win) 后执行：

```bash
git clone https://github.com/WillowYang1998/Buheng-StrideBalance.git
cd Buheng-StrideBalance
```

### 3. 首次启动

双击根目录的 **`启动步衡.bat`**。脚本会自动查找 Python、启动本地服务并打开 `http://127.0.0.1:8766/`。

首次启动时，程序会生成一份**合成示例数据**并在页面顶部显示「示例数据模式」引导条，你可以先随意浏览各个页签了解界面，再按引导完成三步配置：

| 步骤 | 配置内容 | 是否必需 |
|---|---|---|
| ① AI 模型服务（生成计划需要） | 三选一：本地 Ollama（零密钥）／DeepSeek 官方 API／WorkBuddy 云服务，详见下方 A | 生成训练计划/跑鞋分析时必需；不使用这两个功能可跳过 |
| ② 天地图 Key（在线底图需要） | 到天地图开发者中心创建「浏览器端」应用获取 `tk`，点「保存 Key」，详见下方 B | 可选；不填则使用离线路网与轨迹 |
| ③ 佳明中国 Personal API Key（同步手表需要） | 粘贴 Personal API Key 并点「保存凭据」，再点「同步手表」，详见下方 C | 同步真实运动与身体数据时必需 |

三步可按任意顺序完成；完成后点击引导条中的 **「清空示例数据」**，即可清除全部合成数据并开始记录自己的训练。关闭服务请双击 **`停止步衡.bat`**。

> 也可以先手动配置 `config.json`：复制 `config.example.json` 为 `config.json`，按上方 A 节填写 `provider`、`endpoint` 与对应凭据（`apiKey` 或 `publishableKey`）。`config.json` 已被 `.gitignore` 排除，不会被提交。

---

## 凭证申请与安全保存

### A. AI 模型服务（生成计划需要）

步衡支持任何兼容 OpenAI `/v1/chat/completions` 的模型服务，也兼容 WorkBuddy 云服务；不绑定任何单一厂商，无需在代码中硬编码 API Key。这一步的作用只是让「生成本周计划 / 目标训练 / 跑鞋分析」能在本地一键完成；**如果不使用这些一键生成功能，可完全跳过此项**，也可以自行把训练背景整理成文本发给任意自己信任的 AI 工具，再手工回填结果。

在页面首次引导第 ① 步选择服务类型并保存，或手动复制 `config.example.json` 为 `config.json` 填写（已被 `.gitignore` 排除，不会上传）。三选一即可：

| 选择 | 申请方式 | `endpoint` | 凭据 | `model` 示例 | 数据去向 |
|---|---|---|---|---|---|
| **本地 Ollama**（推荐，零密钥） | 安装 [Ollama](https://ollama.com/) 后执行 `ollama pull qwen2.5:14b` | `http://127.0.0.1:11434/v1` | `apiKey` 留空 | `qwen2.5:14b` | **完全本机，不联网** |
| **DeepSeek 官方 API** | 在 [DeepSeek 开放平台](https://platform.deepseek.com/api_keys) 注册、充值并创建以 `sk-` 开头的 API Key（**带连字符的 UUID 是会话/设备 ID，不是 API Key**） | `https://api.deepseek.com/v1` | `apiKey` 填 `sk-...` | `deepseek-flash` | 发往 DeepSeek 云端 |
| **WorkBuddy 云服务**（可选） | 需由 WorkBuddy 为某个应用激活云服务后，从该应用的环境配置取得；**无独立自助申请入口** | `https://<your-app>.app.workbuddy.host` | `publishableKey` 填 `wbpk_...` | `auto` | 发往所填云端端点 |

其他 OpenAI 兼容端点（如本地 LM Studio `http://127.0.0.1:1234/v1`、OpenRouter、硅基流动等）也可在「其他 OpenAI 兼容端点」中填写。调用时本机服务会向所填端点发送训练上下文（年龄、心率区间、配速、近期训练统计等）；请仅使用自己申请并信任的服务端点。若使用本地 Ollama / LM Studio，模型调用全程留在 `127.0.0.1`，不离开本机。

### B. 天地图 Key（在线底图需要）

1. 打开 [天地图开发者中心](https://cloudcenter.tianditu.gov.cn/center/development/developerAuth)，注册并认证为个人开发者。
2. 创建「**浏览器端**」应用，获取 `tk`（旧 `console.tianditu.gov.cn` 已停用）。
3. 在页面「轨迹」页点「设天地图 Key」，或在首次引导第 ② 步填写。
4. Key 仅保存于本项目 `config\tianditu-tk`，支持每行一个 Key 组成轮询池以应对限流；不填时仍可查看离线路网与轨迹。

### C. 佳明中国 Personal API Key（同步手表需要）

1. 按佳明中国 Personal API 的官方流程申请个人开发者密钥（该接口为只读授权，步衡不会写入你的 Garmin Connect 数据）。
2. 在首次引导第 ③ 步粘贴保存，或手动将 Key 写入 `config\garmin\connect-personal-api-key`（单行文本）。
3. 回到页面点击「同步手表」，首次同步会自动回填去年 1 月 1 日至今的日汇总与睡眠汇总（约 1 分钟），之后为增量同步（通常数秒）。

> **安全提示**：不要把任何 Key 粘贴到聊天、issue、截图或公开仓库中；若怀疑泄露，请立即在对应平台吊销并重新生成。

---

## 日常使用

1. 双击 `启动步衡.bat` → 浏览器打开工作台。
2. 点页签栏「**同步手表**」增量拉取新活动、轨迹与身体状态。
3. 在「常规训练」设置本周可训练天数、调整规则后点「**生成本周计划**」；每周结束点「**保存本周计划**」归档。
4. 在「身体基础 → 配速校准」按体感填写 easy / tempo 与速度锚点，可显著提升计划贴合度。
5. 需要导入手表时，点「**导出佳明课程 (.fit)**」，解压后把 `.fit` 复制到 `GARMIN/NewFiles`（或 `GARMIN/Workouts`），拔线后在手表「训练 → 我的训练」中选择。

---

## 目录结构

```
Buheng-StrideBalance/
├── README.md                  本说明
├── 启动步衡.bat                一键启动本地服务并打开工作台
├── 停止步衡.bat                停止本地服务
├── 打开步衡.html               双击入口（服务在跑则跳转，否则给出提示）
├── config.example.json        AI 模型服务配置空模板（复制为 config.json 使用）
├── requirements-optional.txt  可选依赖（轨迹图导出：fitparse、gpxpy）
├── .gitattributes             统一换行符（.bat / .html 保持 CRLF）
├── .gitignore                 排除个人数据、私有配置与运行产物
├── LICENSE                    MIT 许可证
├── scripts\
│   ├── server.py              本地 HTTP 服务（标准库，零依赖）
│   ├── sample_data.py         合成示例数据生成与首次初始化
│   ├── garmin_client.py       佳明中国 Personal API 只读客户端
│   ├── garmin_sync.py         增量同步与历史回填
│   ├── fetch_overview.py      全量活动统计与训练总览生成
│   ├── export_tracks.py       FIT → GPX + SVG 轨迹图
│   ├── fit_export.py          训练计划 → Garmin .fit 课程
│   ├── plan_engine.py         7 天微周期计划引擎
│   ├── pace_engine.py         配速基准与 RPE 校准
│   ├── body_engine.py         心率区间与跑鞋档案
│   ├── cycle_engine.py        经期阶段引擎
│   ├── race_engine.py         比赛日历与减量约束
│   ├── history_engine.py      历史计划与周档案
│   ├── week_store.py          ISO 周键读写与对齐
│   ├── goal_target.py         目标原文解析（距离 / 成绩 / 日期）与目标配速评估
│   ├── map_engine.py          天地图代理、OSM 路网与轨迹地图
│   ├── llm_client.py          多 Provider 大模型客户端（OpenAI 兼容 / WorkBuddy 云服务）
│   ├── strength_library.py    力量动作库
│   ├── training_methods.py    训练方法学与课型模板
│   ├── regenerate_shoes.py    按拆解资料重算跑鞋档案（维护脚本）
│   ├── theme.py / theme_build.py   主题配色后端与生成器（色源为 web/themes.json）
│   └── ...                    其他辅助模块
├── web\
│   ├── index.html / app.js / md.js   页面、交互与 Markdown 渲染
│   ├── themes.json / theme.css / theme.js   主题色源与自动生成的三套主题
│   └── vendor\leaflet\               本地化 Leaflet 1.9.4（离线可用，BSD-2-Clause，附 LICENSE）
├── data_sample\               合成示例数据（不含真实个人信息）
├── data\                      运行时生成，已 gitignore，不随仓库分发
└── config\                    运行期凭据目录（天地图 tk、佳明 Key 缓存），已 gitignore，不随仓库分发
```

---

## 常见问题

**Q：启动后浏览器打不开，或提示端口被占用？**
A：默认端口为 `8766`。检查是否已有服务在运行（再次双击 `启动步衡.bat` 会直接打开页面），或用 `netstat -ano | findstr ":8766"` 查看占用进程并结束。

**Q：点「同步手表」报「未配置佳明凭据」？**
A：确认项目目录内 `config\garmin\connect-personal-api-key` 存在且内容正确；也可在首次引导第 ③ 步重新保存。

**Q：地图只有路网、没有底图？**
A：未配置天地图 `tk` 时默认显示离线路网，这是预期行为；按上文 B 节申请并填入 Key 即可启用在线底图。

**Q：误把示例数据当成自己的记录了怎么办？**
A：页顶「示例数据模式」横幅提供「清空示例数据」按钮，只删示例清单内文件；若已手动录入数据，请在执行前确认。

**Q：升级代码后个人数据会丢吗？**
A：不会。`git pull` 只更新代码与 `data_sample/`，不会触碰已被忽略的 `data/`、`config/` 下的凭据与 `config.json`。

---

## 贡献

欢迎提交 Issue 与 Pull Request。提交前请确认：

- 不包含任何真实个人数据、轨迹、生理记录或 API Key；
- 所有新增的可配置项均遵循「本机保存、不入库」原则；
- 前端修改后在本地端口完整验证主要页签。

---

## 许可证

本项目采用 [MIT License](LICENSE) 开源。

---

## 作者

**WillowYang1998** · [Buheng-StrideBalance](https://github.com/WillowYang1998/Buheng-StrideBalance)

> 本项目仅供个人训练管理与学习交流，不构成医疗或专业训练建议；佳明与天地图相关服务的使用请遵守各自平台条款。
