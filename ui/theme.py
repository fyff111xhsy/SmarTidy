"""SmarTidy 现代 Agent 风格视觉主题配置。

文件作用：
- 集中管理所有界面颜色（亮色/暗色双模式元组）、字号、圆角与间距常量。
- 作为 UI 层的单一视觉事实来源，开发者后续想换配色或调整字体只需修改本文件。

颜色元组约定：
- CustomTkinter 支持 `(light_color, dark_color)` 元组，会随系统主题或用户切换自动生效。
"""

from __future__ import annotations

# 背景与卡片层级（克制的冷灰 + 纯白/深石板色，模拟现代 AI Agent 工作台）
COLOR_BG = ("#F6F7FB", "#0F1117")
COLOR_SIDEBAR = ("#FFFFFF", "#161922")
COLOR_SURFACE = ("#FFFFFF", "#1B1F2A")
COLOR_SURFACE_MUTED = ("#F1F3F9", "#232836")
COLOR_BORDER = ("#E2E6F0", "#2A3042")

# 品牌主色与语义色
COLOR_PRIMARY = ("#4F46E5", "#6366F1")
COLOR_PRIMARY_HOVER = ("#4338CA", "#4F46E5")
COLOR_TEXT = ("#111827", "#F3F4F6")
COLOR_TEXT_SECONDARY = ("#6B7280", "#9CA3AF")
COLOR_TEXT_MUTED = ("#9CA3AF", "#6B7280")

# 状态徽章色（背景, 文字）
BADGE_MATCH_BG = ("#ECFDF5", "#0E2E24")
BADGE_MATCH_FG = ("#047857", "#34D399")

BADGE_WARN_BG = ("#FFFBEB", "#33260B")
BADGE_WARN_FG = ("#B45309", "#FBBF24")

BADGE_DUP_BG = ("#F5F3FF", "#271F45")
BADGE_DUP_FG = ("#6D28D9", "#A78BFA")

BADGE_AI_BG = ("#EEF2FF", "#1E2247")
BADGE_AI_FG = ("#4338CA", "#818CF8")

BADGE_ERROR_BG = ("#FEF2F2", "#3A181B")
BADGE_ERROR_FG = ("#B91C1C", "#F87171")

BADGE_NEUTRAL_BG = ("#F3F4F6", "#252A36")
BADGE_NEUTRAL_FG = ("#4B5563", "#D1D5DB")

# 预览卡片与目标目录胶囊语义色（亮色, 深色）
# 匹配/已有目录（柔和薄荷绿系）
CARD_EXISTING_BG = ("#F0FDF7", "#11241E")
CARD_EXISTING_BORDER = ("#A7F3D0", "#1E4D3D")
DEST_EXISTING_BG = ("#D1FAE5", "#143D30")
DEST_EXISTING_FG = ("#065F46", "#6EE7B7")

# 需要新建目录（柔和暖琥珀系 —— 图书馆待请示/已批准新建与常规/原地新建目录统一共用）
CARD_NEW_DIR_BG = ("#FFFBEB", "#2B2111")
CARD_NEW_DIR_BORDER = ("#FCD34D", "#6B4C18")
CARD_PENDING_BORDER = ("#D97706", "#F59E0B")
DEST_NEW_BG = ("#FEF3C7", "#423012")
DEST_NEW_FG = ("#92400E", "#FCD34D")

# 重复隔离至已有目录（柔和淡紫系）
CARD_DUP_BG = ("#F5F3FF", "#1F1B33")
CARD_DUP_BORDER = ("#C4B5FD", "#4C3B82")
DEST_DUP_BG = ("#EDE9FE", "#32275C")
DEST_DUP_FG = ("#5B21B6", "#C4B5FD")

# 导航选中高亮
NAV_ACTIVE_BG = ("#EEF2FF", "#232946")
NAV_ACTIVE_FG = ("#4F46E5", "#818CF8")
NAV_IDLE_FG = ("#4B5563", "#9CA3AF")
NAV_HOVER_BG = ("#F3F4F6", "#1F2433")

# 圆角与间距规范（整体圆润柔和，保持 height >= 2 * corner_radius）
RADIUS_CARD = 18
RADIUS_ROW = 14
RADIUS_BTN = 12
RADIUS_INPUT = 12
RADIUS_BADGE = 10
RADIUS_PILL = 12
RADIUS_CHECKBOX = 6

# 预览列表单页最大渲染条数（防止几千个文件同时渲染导致 Tkinter 卡顿）
PREVIEW_PAGE_SIZE = 40
