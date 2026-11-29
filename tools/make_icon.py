"""从 assets/icon-source.png 生成应用图标（PNG + ICO）。"""
from __future__ import annotations

from pathlib import Path

from PIL import Image, ImageDraw, ImageFilter

ROOT = Path(__file__).resolve().parent.parent
ASSETS = ROOT / "assets"
SOURCE = ASSETS / "icon-source.png"
SIZE = 1024
# 源图 1254×1254：蓝色圆角方块实际范围约 136..1119，外侧是阴影。
CROP = (136, 136, 1119, 1119)
RADIUS = 210


def rounded_mask(size: int, radius: int) -> Image.Image:
    mask = Image.new("L", (size, size), 0)
    draw = ImageDraw.Draw(mask)
    draw.rounded_rectangle((0, 0, size - 1, size - 1), radius=radius, fill=255)
    return mask


def main() -> None:
    if not SOURCE.exists():
        raise SystemExit(f"找不到源图标：{SOURCE}")
    ASSETS.mkdir(parents=True, exist_ok=True)

    with Image.open(SOURCE) as source:
        tile = source.convert("RGBA").crop(CROP)
        tile = tile.resize((SIZE, SIZE), Image.Resampling.LANCZOS)

    crop_w = CROP[2] - CROP[0]
    radius = round(RADIUS * SIZE / crop_w)
    mask = rounded_mask(SIZE, radius)
    icon = Image.new("RGBA", (SIZE, SIZE), (0, 0, 0, 0))
    icon.paste(tile, (0, 0), mask)

    icon.save(ASSETS / "icon.png", "PNG")
    # 界面按实际显示尺寸预渲染，避免 Tk 用最近邻缩放产生锯齿。
    for display_size in (42, 64):
        small = icon.resize(
            (display_size, display_size), Image.Resampling.LANCZOS
        )
        # 小尺寸下 LANCZOS 会偏软，轻微锐化让边缘更干净。
        plate = Image.new("RGBA", small.size, (242, 242, 247, 255))
        plate.alpha_composite(small)
        sharp = plate.convert("RGB").filter(
            ImageFilter.UnsharpMask(radius=0.5, percent=70, threshold=2)
        ).convert("RGBA")
        sharp.putalpha(small.getchannel("A"))
        sharp.save(ASSETS / f"icon-{display_size}.png", "PNG")
    ico_sizes = [(256, 256), (128, 128), (64, 64), (48, 48), (32, 32), (16, 16)]
    icon.save(ASSETS / "icon.ico", "ICO", sizes=ico_sizes)
    # 给快捷方式用独立文件名，避免 Windows 继续显示旧图标缓存。
    icon.save(ASSETS / "app-icon.ico", "ICO", sizes=ico_sizes)
    print(f"已生成 {ASSETS / 'icon.png'}")
    print(f"已生成 {ASSETS / 'icon.ico'}")
    print(f"已生成 {ASSETS / 'app-icon.ico'}")


if __name__ == "__main__":
    main()
