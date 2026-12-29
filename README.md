# SmartTidy（智能文件整理与批量归档助手）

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

## 核心亮点（v1.5.0）

- **体检看板**：支持 `类型分布`、`重复文件组`（保留/待隔离对照）与 `大文件 Top 5` 三视图切换。
- **双视图预览 & 可解释依据**：支持 `列表` / `目录分组` 切换、单条局部无闪烁勾选、分类依据展示及自动记住最近目录。
- **图书馆归档模式**：支持跨画像语义匹配、**跨库 SHA-256 重复检测**、未批准新建目录硬拦截及下拉改派现有目录。
- **全流程异步防卡顿**：扫描、方案生成（含图书馆扫描与 AI API 调用）、整理执行（带实时进度条）与一键撤销全部后台线程执行。
- **历史审计与安全规则**：历史批次支持查看明细弹窗、打开目录与导出 CSV；自定义规则支持目录名合法性校验与冲突扩展名自动迁移。

## 目录结构

```text
SmartTidy/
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
├── tests/                     # pytest 自动化测试（33 项）
└── docs/                      # 课程全套文档
```

## 测试与代码检查

```powershell
uv run pytest -v
uv run ruff check .
```

## 打包说明

当前开发阶段推荐使用 `uv run python app.py` 直接运行调试；待全部功能实现定稿后再进行 Windows `.exe` 打包。
