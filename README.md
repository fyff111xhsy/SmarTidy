# SmartTidy（智能文件整理与批量归档助手）

现代软件设计课程项目 —— 基于 Python + `CustomTkinter` 的本地化智能文件整理桌面软件。

核心理念：**先扫描分析 → 再预览方案 → 安全执行 → 随时撤销（Undo）**。  
默认**离线可用**（`MOCK_MODE=true`），支持可选接入 DeepSeek API（`deepseek-v4-flash`）进行语义分类优化，断网或无 Key 时自动降级到本地规则引擎。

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

## DeepSeek API 配置（可选）

编辑 `.env` 文件（注意：旧模型名 `deepseek-chat` / `deepseek-reasoner` 已停用）：

```ini
MOCK_MODE=false
AI_API_KEY=sk-你的DeepSeek密钥
AI_BASE_URL=https://api.deepseek.com
AI_MODEL=deepseek-v4-flash
AI_TIMEOUT_SECONDS=15
```

> **隐私、护栏与降级说明**：仅发送文件名、扩展名等元信息，**绝不读取或上传文件内容**。图书馆模式下强制传入现有目录白名单并执行后置路径校验；任何超时、截断或 HTTP 异常都会自动降级为本地规则。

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
│   ├── settings.py            # 常规偏好、5套人群画像预设与自定义规则持久化
│   ├── scanner.py             # 只读扫描、统计与两阶段 SHA-256 重复检测
│   ├── rules.py               # 本地规则分类引擎与目标目录防嵌套校验
│   ├── library.py             # 图书馆归档模式（扩展名画像匹配 + 缺目录请示）
│   ├── ai_planner.py          # DeepSeek v4 增强 + 白名单护栏 + 快速降级
│   ├── db.py                  # SQLite 历史批次与操作日志（线程锁 + 短连接）
│   ├── executor.py            # 安全移动、冲突改名、进度回调与安全边界撤销
│   └── reporter.py            # CSV / Markdown 整理报告导出
├── ui/                        # 【成员 B 主责】现代 Agent 风格 CustomTkinter 界面
│   ├── theme.py               # 亮/暗双模式视觉主题 Token
│   ├── state.py               # 无界面会话状态模型与改派逻辑
│   ├── main_window.py         # 主窗口导航壳层与后台线程调度
│   ├── components/
│   │   └── widgets.py         # 通用卡片、状态徽章与格式化组件
│   └── views/
│       ├── scan_view.py       # ① 扫描与体检看板页
│       ├── preview_view.py    # ② 预览卡片、筛选审批、改派与执行进度页
│       ├── history_view.py    # ③ 历史批次与一键撤销页
│       └── settings_view.py   # ④ 常规偏好、人群画像与自定义规则编辑页
├── scripts/
│   └── generate_demo_files.py # 生成标准演示目录（demo_workspace + demo_library）
├── tests/                     # pytest 自动化测试（25 项）
└── docs/                      # 课程全套文档
```

## 测试与代码检查

```powershell
uv run pytest -v
uv run ruff check .
```

## 打包为 EXE（Windows）

```powershell
uv run pyinstaller --noconfirm --windowed --collect-data customtkinter --name SmartTidy app.py
```

打包产物位于 `dist/SmartTidy/SmartTidy.exe`。
