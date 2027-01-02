"""体验测试数据集一键生成脚本。

文件作用：
- 生成 `demo_workspace/`（138 个文件，分布在根目录与 6 个杂乱子目录）：
  涵盖学习/考研、软件工程项目、财务发票/合同证照、办公求职、生活自建主题、
  图片/截图/壁纸、软件安装包/压缩包、视频、音频、设计/字体、代码、数据配置、
  游戏/小众低把握度文件、源内重复组、跨库重复、同大小异内容对照、0 字节占位与 `.gitignore`。
- 生成 `demo_library/`（一半已建，一半刻意留空不建）：
  - 已建：1~2 级样本目录、易错配对照 `01_文档资料/PDF文档`、个性化样本目录 `百宝箱`、
    4 个用户自建空目录（`考研数学`、`装修清单`、`吉他谱`、`旅行攻略`）与 `10_重复文件`；
  - 刻意留空不建：视频、音频、代码、数据与配置、设计/字体、游戏杂项，
    方便测试「自建目录识别」「待确认新建文件夹」「绑定并记住」与「把握度不足拒绝放入」。
- 提示：体验测试全程请使用本脚本生成的临时目录，切勿直接操作个人桌面。
"""

from __future__ import annotations

import shutil
from pathlib import Path

_SHARED_COURSE_DUP = b"%PDF-1.4 shared-dup-course-notes-2026\n" + b"A" * 4096
_SHARED_SCREENSHOT_DUP = b"\x89PNG\r\n\x1a\nshared-dup-screenshot\n" + b"B" * 2048
_SHARED_INVOICE_DUP = b"%PDF-1.4 shared-dup-aliyun-invoice-2026\n" + b"C" * 1536
_SHARED_CROSS_LIB_PHOTO = b"\xff\xd8\xffshared-cross-library-graduation-photo\n" + b"D" * 3072


def _make_payload(rel_path: str, size_bytes: int) -> bytes:
    """生成带确定性签名的轻量测试内容，确保非重复文件哈希互不相同。"""
    ext = Path(rel_path).suffix.lower()
    if ext == ".pdf":
        header = f"%PDF-1.4 demo:{rel_path}\n".encode()
    elif ext == ".png":
        header = f"\x89PNG\r\n\x1a\ndemo:{rel_path}\n".encode()
    elif ext in {".jpg", ".jpeg"}:
        header = f"\xff\xd8\xffdemo:{rel_path}\n".encode()
    elif ext == ".mp3":
        header = f"ID3demo:{rel_path}\n".encode()
    elif ext == ".zip":
        header = f"PK\x03\x04demo:{rel_path}\n".encode()
    elif ext == ".exe":
        header = f"MZdemo:{rel_path}\n".encode()
    else:
        header = f"demo:{rel_path}\n".encode()

    if size_bytes <= len(header):
        return header[:size_bytes]
    pad_unit = f"[{rel_path}]".encode()
    needed = size_bytes - len(header)
    repeats = (needed // len(pad_unit)) + 1
    return header + (pad_unit * repeats)[:needed]


def _write_file(root: Path, rel_path: str, content: bytes) -> None:
    target = root / rel_path
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_bytes(content)


def generate_demo_workspace(base_dir: Path | None = None) -> Path:
    """生成 138 个模拟杂乱文件，用于全面测试本地规则与 AI 语义整理。"""
    target = base_dir or (Path(__file__).resolve().parent.parent / "demo_workspace")
    if target.exists():
        shutil.rmtree(target)
    target.mkdir(parents=True, exist_ok=True)

    # (相对路径, 近似字节数) —— 非空文件通过路径签名保证内容互异
    regular_specs: list[tuple[str, int]] = [
        # 1. 学习与课程 / 考研数学（22 个）
        ("张宇1000题.pdf", 32_768),
        ("李林六套卷.pdf", 28_672),
        ("高数第3讲_极限与连续.mp4", 65_536),
        ("线性代数错题本.docx", 12_288),
        ("概率论公式速查.png", 8_192),
        ("考研数学真题合集2015_2025.zip", 49_152),
        ("数一模拟卷评分标准.pdf", 16_384),
        ("微分方程专题笔记.md", 4_096),
        ("操作系统实验报告.docx", 14_336),
        ("计算机网络课件_第4章.pptx", 24_576),
        ("期末项目/软件工程设计说明书.docx", 18_432),
        ("期末项目/需求评审记录.md", 3_072),
        ("期末项目/实验数据_data.csv", 6_144),
        ("期末项目/架构图_01.png", 10_240),
        ("期末项目/main_service.py", 4_096),
        ("期末项目/demo演示.mp4", 57_344),
        ("英语六级真题2025.pdf", 22_528),
        ("毕业论文文献综述.caj", 20_480),
        ("算法导论电子书.epub", 40_960),
        ("开题报告终稿.docx", 15_360),
        ("参考文献_AI文件分类.pdf", 18_432),
        ("读书笔记.md", 2_048),
        # 2. 财务票据与合同证照（18 个，含跨类截图线索）
        ("腾讯云服务器发票.ofd", 6_144),
        ("微信接收/微信支付发票截图.png", 9_216),
        ("出差报销/高铁电子客票行程单.pdf", 7_168),
        ("出差报销/差旅报销汇总表.xlsx", 11_264),
        ("出差报销/酒店住宿水单.jpg", 8_192),
        ("出差报销/打车电子发票_0312.pdf", 5_120),
        ("出差报销/餐饮报销凭证.ofd", 4_096),
        ("公司采购增值税发票.pdf", 9_216),
        ("宽带缴费账单.pdf", 6_144),
        ("微信接收/物业费收据.png", 7_168),
        ("新公寓租赁协议.docx", 13_312),
        ("房屋租赁补充协议.docx", 9_216),
        ("劳动合同扫描件.pdf", 19_456),
        ("项目保密协议NDA.pdf", 11_264),
        ("身份证正反面扫描.jpg", 12_288),
        ("英语六级成绩证书.png", 10_240),
        ("毕业学位证书扫描.pdf", 16_384),
        # 3. 办公文档与求职（18 个，含多份普通 .docx 测试 PDF文档 防错配纠偏）
        ("张三_个人简历_2026.docx", 10_240),
        ("英文Resume_2026.pdf", 9_216),
        ("前端面试八股文整理.md", 8_192),
        ("个人作品集展示.pptx", 30_720),
        ("实习证明扫描件.pdf", 8_192),
        ("项目立项说明.docx", 11_264),
        ("内部通知公告.docx", 5_120),
        ("部门会议纪要_0318.docx", 6_144),
        ("季度工作总结.docx", 14_336),
        ("产品需求PRD_v2.docx", 17_408),
        ("桌面杂物/备忘草稿.docx", 4_096),
        ("年度部门预算表.xlsx", 13_312),
        ("客户产品报价单.xlsx", 10_240),
        ("项目排期甘特图.xlsx", 12_288),
        ("工作周报模板.pptx", 16_384),
        ("季度复盘汇报.pptx", 26_624),
        ("行业白皮书2026.pdf", 36_864),
        ("设备使用说明书.pdf", 24_576),
        # 4. 生活自建主题（14 个，精准对应 demo_library 中 3 个自建空目录）
        ("客厅瓷砖报价.xlsx", 8_192),
        ("水电改造预算表.pdf", 12_288),
        ("主卧软装搭配参考.jpg", 14_336),
        ("厨房橱柜尺寸说明.docx", 7_168),
        ("微信接收/装修材料清单.pdf", 9_216),
        ("晴天吉他谱.pdf", 10_240),
        ("七里香指弹谱.png", 11_264),
        ("民谣和弦练习笔记.txt", 3_072),
        ("吉他扫弦节拍练习.mp3", 18_432),
        ("川西自驾行程攻略.docx", 15_360),
        ("京都自由行预算表.xlsx", 9_216),
        ("机票预订确认单.pdf", 6_144),
        ("微信接收/酒店入住凭证.png", 8_192),
        ("新疆路线地图.jpg", 20_480),
        # 5. 图片、截图、壁纸与摄影（14 个）
        ("微信接收/微信截图_报错日志.png", 7_168),
        ("网页长截图_接口文档.png", 18_432),
        ("桌面杂物/Snipaste_20260401.png", 9_216),
        ("校园风景.jpg", 16_384),
        ("毕业合影_2026.jpg", 24_576),
        ("周末露营合照.jpeg", 20_480),
        ("宠物猫咪日常.heic", 15_360),
        ("4K星空壁纸.jpg", 45_056),
        ("极简深色桌面壁纸.png", 32_768),
        ("活动宣传海报.webp", 14_336),
        ("产品图精修.bmp", 28_672),
        ("趣味表情包.gif", 6_144),
        ("品牌矢量图标.svg", 3_072),
        # 6. 软件安装包与压缩包（8 个）
        ("浏览器下载/python_tool_setup.exe", 53_248),
        ("浏览器下载/vscode_installer.msi", 61_440),
        ("浏览器下载/ubuntu_live.iso", 65_536),
        ("浏览器下载/效率工具.apk", 36_864),
        ("项目资料备份.zip", 40_960),
        ("历史归档_2025.7z", 34_816),
        ("源码发布包.tar.gz", 26_624),
        ("素材合集.rar", 38_912),
        # 7. 图书馆刻意未建对应目录的类别（34 个：测试待确认新建 / 映射记忆 / 把握度拒绝）
        ("公司年会剪辑.mp4", 65_536),
        ("航拍城市夜景.mov", 57_344),
        ("教程录屏_Git入门.mkv", 49_152),
        ("老电影片段.avi", 61_440),
        ("短视频素材01.webm", 32_768),
        ("演讲录像.wmv", 45_056),
        ("周杰伦_晴天.flac", 40_960),
        ("轻音乐专注歌单.mp3", 28_672),
        ("课堂录音片段.m4a", 22_528),
        ("微信接收/语音备忘录_01.amr", 8_192),
        ("播客_科技早知道.ogg", 24_576),
        ("手机铃声.m4r", 5_120),
        ("海报主视觉.psd", 49_152),
        ("品牌Logo矢量.ai", 20_480),
        ("思源黑体.ttf", 36_864),
        ("方正楷体.ttc", 45_056),
        ("网页图标字体.woff2", 14_336),
        ("UI原型稿.fig", 28_672),
        ("data_clean.py", 4_096),
        ("app_frontend.tsx", 5_120),
        ("styles.css", 3_072),
        ("index.html", 2_048),
        ("deploy.sh", 1_536),
        ("Dockerfile", 1_024),
        ("config_backup.json", 2_048),
        ("settings.yaml", 1_536),
        ("app_error.log", 8_192),
        ("users_dump.sql", 12_288),
        ("metrics.db", 16_384),
        ("新建文件夹/原神存档备份.dat", 10_240),
        ("新建文件夹/星露谷物语Mod配置.ini", 2_048),
        ("新建文件夹/自定义皮肤包.xyz", 6_144),
        ("新建文件夹/加密备份卷.bin", 14_336),
        ("无后缀备忘", 512),
    ]

    for rel_path, size_bytes in regular_specs:
        _write_file(target, rel_path, _make_payload(rel_path, size_bytes))

    # 8. 重复文件组、跨库重复、同大小异内容对照、0 字节占位与点开头配置文件（12 个）
    exact_files: dict[str, bytes] = {
        "数据结构_期末复习重点.pdf": _SHARED_COURSE_DUP,
        "数据结构_期末复习重点_副本.pdf": _SHARED_COURSE_DUP,
        "桌面截图_20261220.png": _SHARED_SCREENSHOT_DUP,
        "桌面截图_重复拷贝.png": _SHARED_SCREENSHOT_DUP,
        "2026阿里云电子发票.pdf": _SHARED_INVOICE_DUP,
        "2026阿里云电子发票_备份.pdf": _SHARED_INVOICE_DUP,
        # 跨库重复（与 demo_library/02_图片与素材/生活照片/毕业合照_存底.jpg 字节完全一致）
        "毕业合照_待整理副本.jpg": _SHARED_CROSS_LIB_PHOTO,
        # 同大小但内容不同（验证不误判重复）
        "same_size_A.txt": b"1234567890" * 10,
        "same_size_B.txt": b"abcdefghij" * 10,
        # 0 字节占位文件（验证不误判重复）
        "empty_placeholder_1.txt": b"",
        "新建文件夹/__init__.py": b"",
        # 点开头配置文件（可在设置中切换扫描开关）
        ".gitignore": b"__pycache__/\n*.pyc\n.env\n",
    }
    for rel_path, content in exact_files.items():
        _write_file(target, rel_path, content)

    return target


def generate_demo_library(base_dir: Path | None = None) -> Path:
    """生成“一半已建、一半刻意留空不建”的模拟现有分类目标目录。"""
    lib = base_dir or (Path(__file__).resolve().parent.parent / "demo_library")
    if lib.exists():
        shutil.rmtree(lib)

    # 已建 1~2 级样本目录（涵盖文档、图片、软件与压缩、个性化百宝箱与重复隔离）
    seeded_files: dict[str, bytes] = {
        "01_文档资料/PDF文档/往期行业报告.pdf": _make_payload("lib/pdf_1", 12_288),
        "01_文档资料/PDF文档/软件架构指南.pdf": _make_payload("lib/pdf_2", 18_432),
        "01_文档资料/发票/往期差旅电子发票.pdf": _make_payload("lib/inv_1", 6_144),
        "01_文档资料/发票/2025办公采购发票.ofd": _make_payload("lib/inv_2", 5_120),
        "01_文档资料/简历/2025版个人简历.pdf": _make_payload("lib/cv_1", 9_216),
        "01_文档资料/简历/英文简历归档.docx": _make_payload("lib/cv_2", 8_192),
        "01_文档资料/课程资料/数据结构讲义.pdf": _make_payload("lib/course_1", 16_384),
        "01_文档资料/课程资料/操作系统复习提纲.docx": _make_payload("lib/course_2", 11_264),
        "02_图片与素材/生活照片/毕业合照_存底.jpg": _SHARED_CROSS_LIB_PHOTO,
        "02_图片与素材/生活照片/宿舍日常.png": _make_payload("lib/photo_2", 14_336),
        "02_图片与素材/屏幕截图/系统设置截图.png": _make_payload("lib/shot_1", 7_168),
        "02_图片与素材/屏幕截图/网页报错截图.png": _make_payload("lib/shot_2", 8_192),
        "03_软件与压缩/历史存档.zip": _make_payload("lib/arch_1", 24_576),
        "03_软件与压缩/常用工具安装器.exe": _make_payload("lib/exe_1", 32_768),
        # 个性化命名目录（演示 AI 借助样本文件名理解目录含义）
        "百宝箱/租房合同.docx": _make_payload("lib/vault_1", 10_240),
        "百宝箱/水电账单.xlsx": _make_payload("lib/vault_2", 6_144),
    }
    for rel_path, content in seeded_files.items():
        _write_file(lib, rel_path, content)

    # 刻意保留的空目录：4 个用户自建主题目录 + 既有重复文件目录
    empty_dirs = (
        "考研数学",
        "装修清单",
        "吉他谱",
        "旅行攻略",
        "10_重复文件",
    )
    for rel_dir in empty_dirs:
        (lib / rel_dir).mkdir(parents=True, exist_ok=True)

    return lib


if __name__ == "__main__":
    demo_path = generate_demo_workspace()
    lib_path = generate_demo_library()

    ws_files = [p for p in demo_path.rglob("*") if p.is_file()]
    ws_subdirs = sorted({p.relative_to(demo_path).parts[0] for p in ws_files if len(p.relative_to(demo_path).parts) > 1})
    lib_dirs = sorted(p.name for p in lib_path.iterdir() if p.is_dir())

    print(f"已生成待整理测试目录：{demo_path}（共 {len(ws_files)} 个文件，{len(ws_subdirs)} 个子目录：{'、'.join(ws_subdirs)}）")
    print(f"已生成半建半留目标目录：{lib_path}")
    print(f"  - 已建目录（含 4 个自建空目录 + 既有重复目录）：{'、'.join(lib_dirs)}")
    print("  - 刻意留空未建（用于测试待确认新建 / 绑定记忆 / 把握度拒绝）：视频、音频、代码、数据与配置、设计/字体、游戏杂项")
    print(
        "请在 SmarTidy 中选择 demo_workspace 扫描，体验「原地 AI 语义整理」"
        "或勾选「按已有分类归档」+ AI 智能补全投递到 demo_library。"
    )
