#!/usr/bin/env python3
"""
生成官方插件的商店图标与封面：store/<插件标识>/icon.png、cover.png。

图片是统一风格的“标题卡”（渐变底色、图案、插件名称），用于在没有专门设计的图片时让商店和“已安装”卡片可以区分。
有了正式设计的图片后，直接替换对应的 PNG 即可，不需要再运行本脚本。

布局约定（与 BetterGI 插件页一致，见主程序 Docs/design/plugin-store.md 第 6 节）：
- 封面 16:9。卡片按宽度等比缩放，左上、右上角会叠加“官方”“已安装”等标记，所以四角不放内容；
  详情页横幅高 200、按宽度裁切，只显示中间约 40% 的高度，所以标题和副标题放在垂直方向的中部。
- 图标 1:1，客户端会裁成圆角，图案留出边距。

用法：python tools/store/make_artwork.py [插件标识 ...]（不带参数时生成全部）。需要 Pillow 和 Noto Sans CJK 字体。
"""

from __future__ import annotations

import math
import sys
from dataclasses import dataclass
from pathlib import Path

from PIL import Image, ImageDraw, ImageFilter, ImageFont

# 仓库根目录与商店信息目录
ROOT = Path(__file__).resolve().parents[2]
STORE_DIR = ROOT / "store"

# 输出尺寸与超采样倍数（先按倍数绘制再缩小，得到平滑边缘）
COVER_SIZE = (1280, 720)
ICON_SIZE = 256
SCALE = 2

# 字体：Noto Sans CJK 的 ttc 中第 2 个字形为简体中文（SC），同时包含拉丁、西里尔、韩文字形
FONT_CANDIDATES = [
    ("/usr/share/fonts/opentype/noto/NotoSansCJK-Bold.ttc", 2),
    ("/usr/share/fonts/noto-cjk/NotoSansCJK-Bold.ttc", 2),
    ("C:/Windows/Fonts/msyhbd.ttc", 0),
]
FONT_CANDIDATES_REGULAR = [
    ("/usr/share/fonts/opentype/noto/NotoSansCJK-Medium.ttc", 2),
    ("/usr/share/fonts/noto-cjk/NotoSansCJK-Medium.ttc", 2),
    ("C:/Windows/Fonts/msyh.ttc", 0),
]


@dataclass(frozen=True)
class Artwork:
    """一个插件的图片参数。"""

    # 封面标题，一般与插件名称相同
    title: str
    # 封面副标题：类别与要点
    subtitle: str
    # 渐变起止颜色（左上 → 右下）
    colors: tuple[str, str]
    # 图案：ocr、teleport、language、resource
    motif: str
    # 图标上的主文字与角标文字（角标可为空）
    glyph: str
    badge: str = ""


# 官方插件的图片参数
ARTWORKS: dict[str, Artwork] = {
    "ppocr_v5": Artwork("PaddleOCR V5 中文", "OCR 模型 · PP-OCRv5 · 中文、英文、日文",
                        ("#2563EB", "#7C3AED"), "ocr", "V5", "中"),
    "ppocr_v5_latin": Artwork("PaddleOCR V5 拉丁语系", "OCR 模型 · PP-OCRv5 · 法语、德语、西班牙语等",
                              ("#0EA5E9", "#2563EB"), "ocr", "V5", "Aa"),
    "ppocr_v5_eslav": Artwork("PaddleOCR V5 斯拉夫语系", "OCR 模型 · PP-OCRv5 · 俄语、乌克兰语、白俄罗斯语",
                              ("#0891B2", "#4F46E5"), "ocr", "V5", "Яя"),
    "ppocr_v5_korean": Artwork("PaddleOCR V5 韩文", "OCR 模型 · PP-OCRv5 · 韩文",
                               ("#DB2777", "#7C3AED"), "ocr", "V5", "한"),
    "ppocr_v4": Artwork("PaddleOCR V4 中文", "OCR 模型 · PP-OCRv4 · 中文",
                        ("#475569", "#2563EB"), "ocr", "V4", "中"),
    "ppocr_v4_en": Artwork("PaddleOCR V4 英文", "OCR 模型 · PP-OCRv4 · 英文、数字",
                           ("#334155", "#0EA5E9"), "ocr", "V4", "EN"),
    "experimental_teleport": Artwork("实验传送", "传送 · 页面状态机 · 安全区拖动 · 滑块缩放",
                                     ("#7C3AED", "#C026D3"), "teleport", ""),
    "lang_it": Artwork("意大利语", "语言 · Italiano · 界面语言与游戏语言",
                       ("#047857", "#0F766E"), "language", "IT"),
    "ncnn_models": Artwork("ncnn 模型", "资源 · ncnn 推理后端的检测、识别与 YOLO 模型",
                           ("#EA580C", "#B45309"), "resource", "ncnn"),
}


def load_font(candidates: list[tuple[str, int]], size: int) -> ImageFont.FreeTypeFont:
    """按候选顺序加载第一个存在的字体。"""
    for path, index in candidates:
        if Path(path).exists():
            return ImageFont.truetype(path, size, index=index)
    raise SystemExit("没有找到 Noto Sans CJK 或微软雅黑字体")


def hex_rgb(value: str) -> tuple[int, int, int]:
    """#RRGGBB 转为 RGB。"""
    value = value.lstrip("#")
    return int(value[0:2], 16), int(value[2:4], 16), int(value[4:6], 16)


def gradient(size: tuple[int, int], start: str, end: str) -> Image.Image:
    """左上到右下的线性渐变。"""
    width, height = size
    a, b = hex_rgb(start), hex_rgb(end)
    # 先生成一条对角方向的渐变带，再拉伸，避免逐像素计算
    steps = 256
    band = Image.new("RGB", (steps, 1))
    for i in range(steps):
        t = i / (steps - 1)
        band.putpixel((i, 0), tuple(round(a[c] + (b[c] - a[c]) * t) for c in range(3)))
    diagonal = int(math.hypot(width, height)) + 2
    strip = band.resize((diagonal, diagonal), Image.BILINEAR)
    angle = math.degrees(math.atan2(height, width))
    rotated = strip.rotate(angle, resample=Image.BILINEAR)
    left = (rotated.width - width) // 2
    top = (rotated.height - height) // 2
    return rotated.crop((left, top, left + width, top + height))


def white(alpha: float) -> tuple[int, int, int, int]:
    """半透明白色。"""
    return 255, 255, 255, round(255 * alpha)


def draw_ocr(layer: ImageDraw.ImageDraw, box: tuple[float, float, float, float], unit: float) -> None:
    """OCR 图案：扫描框四角与几行文字条。"""
    x0, y0, x1, y1 = box
    corner = (x1 - x0) * 0.18
    stroke = max(2, round(unit * 1.4))
    for cx, cy, dx, dy in ((x0, y0, 1, 1), (x1, y0, -1, 1), (x0, y1, 1, -1), (x1, y1, -1, -1)):
        layer.line([(cx, cy + dy * corner), (cx, cy), (cx + dx * corner, cy)], fill=white(0.9), width=stroke, joint="curve")
    # 文字条
    pad = (x1 - x0) * 0.16
    rows = [0.72, 0.9, 0.55, 0.8]
    row_height = (y1 - y0 - pad * 2) / (len(rows) * 1.7)
    for i, length in enumerate(rows):
        top = y0 + pad + i * row_height * 1.7
        right = x0 + pad + (x1 - x0 - pad * 2) * length
        layer.rounded_rectangle([x0 + pad, top, right, top + row_height], radius=row_height / 2, fill=white(0.5))
    # 扫描线
    scan_y = y0 + (y1 - y0) * 0.58
    layer.line([(x0 + pad * 0.5, scan_y), (x1 - pad * 0.5, scan_y)], fill=white(0.95), width=stroke)


def draw_teleport(layer: ImageDraw.ImageDraw, box: tuple[float, float, float, float], unit: float) -> None:
    """传送图案：同心圆与传送锚点菱形。"""
    x0, y0, x1, y1 = box
    cx, cy = (x0 + x1) / 2, (y0 + y1) / 2
    radius = (x1 - x0) / 2
    stroke = max(2, round(unit * 1.2))
    for k, alpha in ((1.0, 0.25), (0.76, 0.4), (0.52, 0.6)):
        r = radius * k
        layer.ellipse([cx - r, cy - r, cx + r, cy + r], outline=white(alpha), width=stroke)
    d = radius * 0.32
    layer.polygon([(cx, cy - d * 1.35), (cx + d, cy), (cx, cy + d * 1.35), (cx - d, cy)], fill=white(0.92))
    inner = d * 0.42
    layer.polygon([(cx, cy - inner * 1.35), (cx + inner, cy), (cx, cy + inner * 1.35), (cx - inner, cy)], fill=(0, 0, 0, 60))


def draw_language(layer: ImageDraw.ImageDraw, box: tuple[float, float, float, float], unit: float, text: str,
                  font: ImageFont.FreeTypeFont) -> None:
    """语言图案：两个交叠的对话气泡，前面的写语言代码，下方是意大利三色条。"""
    x0, y0, x1, y1 = box
    w, h = x1 - x0, y1 - y0
    back = [x0 + w * 0.32, y0 + h * 0.06, x1, y0 + h * 0.56]
    layer.rounded_rectangle(back, radius=h * 0.1, fill=white(0.28))
    front = [x0, y0 + h * 0.3, x0 + w * 0.7, y0 + h * 0.84]
    layer.rounded_rectangle(front, radius=h * 0.1, fill=white(0.92))
    layer.polygon([(front[0] + w * 0.12, front[3] - 1), (front[0] + w * 0.12, front[3] + h * 0.14),
                   (front[0] + w * 0.28, front[3] - 1)], fill=white(0.92))
    tx = (front[0] + front[2]) / 2
    ty = (front[1] + front[3]) / 2
    layer.text((tx, ty), text, font=font, fill=(4, 120, 87, 255), anchor="mm")
    # 意大利三色条
    bar_top = y1 - h * 0.04
    third = w * 0.7 / 3
    for i, color in enumerate(((0, 146, 70, 255), (255, 255, 255, 255), (206, 43, 55, 255))):
        layer.rectangle([x0 + third * i, bar_top, x0 + third * (i + 1), bar_top + h * 0.035], fill=color)


def draw_resource(layer: ImageDraw.ImageDraw, box: tuple[float, float, float, float], unit: float) -> None:
    """资源图案：三层叠放的菱形板。"""
    x0, y0, x1, y1 = box
    cx = (x0 + x1) / 2
    w = (x1 - x0) / 2
    h = w * 0.55
    for i, alpha in enumerate((0.35, 0.6, 0.92)):
        cy = y0 + (y1 - y0) * (0.68 - i * 0.18)
        layer.polygon([(cx, cy - h), (cx + w, cy), (cx, cy + h), (cx - w, cy)], fill=white(alpha))


def draw_motif(layer: ImageDraw.ImageDraw, art: Artwork, box: tuple[float, float, float, float], unit: float,
               font: ImageFont.FreeTypeFont) -> None:
    """按插件类别绘制图案。"""
    if art.motif == "ocr":
        draw_ocr(layer, box, unit)
    elif art.motif == "teleport":
        draw_teleport(layer, box, unit)
    elif art.motif == "language":
        draw_language(layer, box, unit, art.glyph, font)
    elif art.motif == "resource":
        draw_resource(layer, box, unit)


def background(size: tuple[int, int], art: Artwork) -> Image.Image:
    """渐变底色加两个柔和的光斑。"""
    base = gradient(size, *art.colors).convert("RGBA")
    width, height = size
    glow = Image.new("RGBA", size, (0, 0, 0, 0))
    g = ImageDraw.Draw(glow)
    r = height * 0.9
    g.ellipse([width * 0.62 - r, -r * 0.55, width * 0.62 + r, r * 1.45], fill=white(0.10))
    r2 = height * 0.55
    g.ellipse([-r2 * 0.6, height - r2 * 0.7, r2 * 1.2, height + r2 * 1.1], fill=(0, 0, 0, 24))
    glow = glow.filter(ImageFilter.GaussianBlur(height * 0.08))
    return Image.alpha_composite(base, glow)


def fit_font(candidates: list[tuple[str, int]], text: str, size: int, max_width: float) -> ImageFont.FreeTypeFont:
    """字号从 size 开始缩小，直到文字宽度不超过 max_width。"""
    while size > 10:
        font = load_font(candidates, size)
        if font.getlength(text) <= max_width:
            return font
        size -= 2
    return load_font(candidates, size)


def make_cover(art: Artwork) -> Image.Image:
    """生成封面：左侧标题与副标题（垂直居中），右侧图案。"""
    size = (COVER_SIZE[0] * SCALE, COVER_SIZE[1] * SCALE)
    width, height = size
    image = background(size, art)
    layer = Image.new("RGBA", size, (0, 0, 0, 0))
    draw = ImageDraw.Draw(layer)
    unit = SCALE * 4

    # 1. 右侧图案，放在中部偏右，不进入右上角标记区域
    motif_size = height * 0.42
    mx = width * 0.86 - motif_size / 2
    my = height * 0.5 - motif_size / 2
    glyph_font = load_font(FONT_CANDIDATES, round(motif_size * 0.26))
    draw_motif(draw, art, (mx, my, mx + motif_size, my + motif_size), unit, glyph_font)

    # 2. 标题与副标题，垂直居中，避开右侧图案
    left = width * 0.075
    text_width = width * 0.62
    title_font = fit_font(FONT_CANDIDATES, art.title, round(height * 0.125), text_width)
    subtitle_font = fit_font(FONT_CANDIDATES_REGULAR, art.subtitle, round(height * 0.05), text_width)
    gap = height * 0.055
    title_h = title_font.getbbox(art.title, anchor="ls")
    title_height = -title_h[1]
    sub_box = subtitle_font.getbbox(art.subtitle, anchor="lt")
    block = title_height + gap + (sub_box[3] - sub_box[1])
    top = height / 2 - block / 2
    # 标题下方加一层阴影提高可读性
    shadow = Image.new("RGBA", size, (0, 0, 0, 0))
    ImageDraw.Draw(shadow).text((left, top + title_height + SCALE * 3), art.title, font=title_font,
                                fill=(0, 0, 0, 70), anchor="ls")
    shadow = shadow.filter(ImageFilter.GaussianBlur(SCALE * 6))
    image = Image.alpha_composite(image, shadow)
    draw.text((left, top + title_height), art.title, font=title_font, fill=white(1.0), anchor="ls")
    draw.text((left, top + title_height + gap), art.subtitle, font=subtitle_font, fill=white(0.86), anchor="lt")
    # 标题上方的短装饰条
    draw.rounded_rectangle([left, top - height * 0.05, left + width * 0.05, top - height * 0.05 + SCALE * 6],
                           radius=SCALE * 3, fill=white(0.9))

    image = Image.alpha_composite(image, layer)
    return image.convert("RGB").resize(COVER_SIZE, Image.LANCZOS)


def make_icon(art: Artwork) -> Image.Image:
    """生成图标：渐变底色，中间是图案或文字，右下是角标文字。"""
    size = (ICON_SIZE * SCALE, ICON_SIZE * SCALE)
    side = size[0]
    image = background(size, art)
    layer = Image.new("RGBA", size, (0, 0, 0, 0))
    draw = ImageDraw.Draw(layer)
    unit = SCALE * 3

    if art.motif in ("teleport", "resource"):
        pad = side * 0.2
        draw_motif(draw, art, (pad, pad, side - pad, side - pad), unit, load_font(FONT_CANDIDATES, round(side * 0.2)))
        if art.glyph:
            font = fit_font(FONT_CANDIDATES, art.glyph, round(side * 0.16), side * 0.6)
            draw.text((side / 2, side * 0.9), art.glyph, font=font, fill=white(0.95), anchor="ms")
    elif art.motif == "language":
        font = fit_font(FONT_CANDIDATES, art.glyph, round(side * 0.42), side * 0.7)
        draw.text((side / 2, side * 0.47), art.glyph, font=font, fill=white(1.0), anchor="mm")
        third = side * 0.6 / 3
        for i, color in enumerate(((0, 146, 70, 255), (255, 255, 255, 255), (206, 43, 55, 255))):
            draw.rectangle([side * 0.2 + third * i, side * 0.74, side * 0.2 + third * (i + 1), side * 0.79], fill=color)
    else:
        # OCR：扫描框加版本号，右下角是语言
        pad = side * 0.14
        stroke = max(2, round(unit * 1.3))
        corner = side * 0.16
        x0, y0, x1, y1 = pad, pad, side - pad, side - pad
        for cx, cy, dx, dy in ((x0, y0, 1, 1), (x1, y0, -1, 1), (x0, y1, 1, -1), (x1, y1, -1, -1)):
            draw.line([(cx, cy + dy * corner), (cx, cy), (cx + dx * corner, cy)], fill=white(0.75), width=stroke)
        font = fit_font(FONT_CANDIDATES, art.glyph, round(side * 0.36), side * 0.6)
        draw.text((side / 2, side * 0.44), art.glyph, font=font, fill=white(1.0), anchor="mm")
        if art.badge:
            badge_font = fit_font(FONT_CANDIDATES, art.badge, round(side * 0.17), side * 0.4)
            draw.text((side / 2, side * 0.72), art.badge, font=badge_font, fill=white(0.88), anchor="mm")

    image = Image.alpha_composite(image, layer)
    return image.convert("RGB").resize((ICON_SIZE, ICON_SIZE), Image.LANCZOS)


def main(ids: list[str]) -> int:
    """生成指定插件（默认全部）的图片。"""
    targets = ids or list(ARTWORKS)
    for plugin_id in targets:
        art = ARTWORKS.get(plugin_id)
        if art is None:
            print(f"没有 {plugin_id} 的图片参数，请先在 ARTWORKS 中添加", file=sys.stderr)
            return 1
        directory = STORE_DIR / plugin_id
        directory.mkdir(parents=True, exist_ok=True)
        make_cover(art).save(directory / "cover.png", optimize=True)
        make_icon(art).save(directory / "icon.png", optimize=True)
        print(f"{plugin_id}: cover.png {(directory / 'cover.png').stat().st_size // 1024} KB, "
              f"icon.png {(directory / 'icon.png').stat().st_size // 1024} KB")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
