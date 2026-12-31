# SmarTidy（智能文件整理与批量归档助手）

现代软件设计课程项目 —— 基于 Python + `CustomTkinter` 的本地化智能文件整理桌面软件。

核心理念：**先扫描分析 → 再预览方案 → 安全执行 → 随时撤销（Undo）**。  
默认**离线可用**（`MOCK_MODE=true`），支持可选接入任意 OpenAI 兼容 AI API（如 DeepSeek `deepseek-v4-flash`）进行语义分类优化，断网或无 Key 时自动降级到本地规则引擎。

---

## 环境依赖

- 操作系统：Windows 10/11（代码路径使用 `pathlib`，兼容主流桌面平台）
- Python：3.10+（推荐配合 `uv` 与 Python 3.13）
- 主要依赖：`customtkinter`、`openai`、`python-dotenv`、`pytest`、`ruff`、`pyinstaller`

## 快速启动（推荐使用 `uv`）

```powershell
# 1. 创建虚拟环境并安装依赖
uv venv --python 3.13
uv pip install -r requirements.txt

# 2. 复制环境变量配置（默认 MOCK_MODE=true，无需 Key 即可运行）
Copy-Item .env.example .env

# 3. 生成安全演示目录（demo_workspace/ 与 demo_library/，切勿直接测试个人桌面）
uv run python scripts/generate_demo_files.py

# 4. 启动桌面软件
uv run python app.py
```

<details>
<summary>使用标准 pip / venv 启动（备选）</summary>

```powershell
python -m venv .venv
.venv\Scripts\Activate.ps1
pip install -r requirements.txt
Copy-Item .env.example .env
python scripts/generate_demo_files.py
python app.py
```
</details>

## AI API 配置（可选）

编辑 `.env` 文件（支持任意 OpenAI 兼容接口；若使用 DeepSeek，旧模型名 `deepseek-chat` / `deepseek-reasoner` 已停用）：

```ini
MOCK_MODE=false
AI_API_KEY=sk-你的API密钥
AI_BASE_URL=https://api.deepseek.com
AI_MODEL=deepseek-v4-flash
AI_TIMEOUT_SECONDS=15
```

> **隐私、护栏与降级说明**：仅发送文件名、扩展名等元信息，**绝不读取或上传文件内容**。图书馆模式下强制传入现有目录白名单并执行后置路径校验；任何超时、截断或 HTTP 异常都会自动降级为本地规则。

## 核心亮点（v1.7.0）

- **全覆盖分人群规则**：默认 9 大类彻底拆分 **视频 / 音频**、独立 **数据与配置 / 字体**，覆盖 `.aac/.m4r/.amr/.ogg/.wmv/.rmvb/.psd/.html/.css/.h/.sh/.ttf/.ttc` 与 `Dockerfile`/`Makefile` 等特例文件；支持可选扫描点开头配置文件（如 `.gitignore`，始终跳过 OS 垃圾文件）。
- **体检看板**：支持 `类型分布`、`重复文件组`（保留/待隔离对照）与 `大文件 Top 5` 三视图切换。
- **双视图预览 & 语义着色胶囊**：支持 `按类型（一级）` / `按类型（二级细分）` / `按年月` / `混合` 四种模式，`列表` / `目录分组` 切换；预览卡片统一采用薄荷绿（已有目录）、暖琥珀（将新建目录，图书馆与原地模式一致）、淡紫（重复隔离）语义配色与醒目目标目录胶囊，并附配色说明图例、局部无闪烁勾选、分类依据展示及整体圆润视觉风格。
- **图书馆两级归档与映射记忆**：单遍 `os.scandir` 高速扫描并自动识别复用既有重复目录（如 `10_重复文件`），支持前缀剥离、高置信度匹配及顶部快速映射「绑定并记住」（下次自动生效），绝不擅自建二级目录；支持跨画像语义匹配（视频/音频零串台）与**跨库 SHA-256 重复检测**。
- **四标签设置与安全策略**：设置页升级为 `常规与安全` / `人群与规则` / `图书馆映射` / `配置与环境` 四标签，新增自定义忽略目录、重复保留策略（最早/最新/最短名）、同名冲突策略（自动重命名/跳过）、默认预览视图/图书馆模式、映射记忆管理及 JSON 配置导入导出。
- **安全源空目录清理与历史管理**：可选「移动后清理变空的源子目录」（默认关闭，仅清理本次移走过文件的空子目录）；历史批次支持查看明细弹窗、打开目录、导出 CSV、**删除记录 / 清空已撤销**（绝不删除磁盘真实文件）及一键撤销。
- **全流程异步防卡顿**：扫描、方案生成（含图书馆扫描与 AI API 调用）、整理执行（带实时进度条）与一键撤销全部后台线程执行。

## 目录结构

```text
SmarTidy/
├── app.py                     # 程序入口（加载配置、初始化数据库、启动主窗口）
├── requirements.txt           # Python 依赖清单
├── pytest.ini                 # pytest 配置
├── .env.example               # 环境变量模板
├── core/                      # 【成员 A 主责】纯业务逻辑（零 UI 依赖）
│   ├── models.py              # 跨模块数据契约（dataclass）
│   ├── config.py              # 环境配置与默认分类规则
│   ├── settings.py            # 常规偏好、5套人群画像、规则校验与最近目录持久化
│   ├── scanner.py             # 只读扫描、统计与两阶段 SHA-256 重复检测
│   ├── rules.py               # 本地规则分类引擎与目标目录防嵌套校验
│   ├── library.py             # 图书馆模式（跨画像语义匹配 + 跨库去重 + 缺目录请示）
│   ├── ai_planner.py          # AI API 增强 + 白名单护栏 + 快速降级
│   ├── db.py                  # SQLite 历史批次与操作日志（线程锁 + 短连接）
│   ├── executor.py            # 安全移动、冲突改名、进度回调与安全边界撤销
│   └── reporter.py            # CSV（含历史批次导出）与 Markdown 报告导出
├── ui/                        # 【成员 B 主责】现代 Agent 风格 CustomTkinter 界面
│   ├── theme.py               # 亮/暗双模式视觉主题 Token
│   ├── state.py               # 无界面会话状态模型、分组视图与改派逻辑
│   ├── main_window.py         # 主窗口导航壳层与全流程异步线程调度
│   ├── components/
│   │   └── widgets.py         # 通用卡片、状态徽章、中文映射与打开目录辅助
│   └── views/
│       ├── scan_view.py       # ① 扫描与体检看板页（类型/重复/大文件）
│       ├── preview_view.py    # ② 预览卡片/分组视图、理由展示、改派与执行进度页
│       ├── history_view.py    # ③ 历史批次、明细弹窗、导出 CSV 与一键撤销页
│       └── settings_view.py   # ④ 常规偏好、人群画像与自定义规则编辑页
├── scripts/
│   └── generate_demo_files.py # 生成标准演示目录（demo_workspace + demo_library）
├── tests/                     # pytest 自动化测试（56 项）
└── docs/                      # 课程全套文档
```

## 测试与代码检查

```powershell
uv run pytest -v
uv run ruff check .
```

## 打包说明

当前开发阶段推荐使用 `uv run python app.py` 直接运行调试；待全部功能实现定稿后再进行 Windows `.exe` 打包。
