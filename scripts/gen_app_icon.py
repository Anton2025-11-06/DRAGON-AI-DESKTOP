# -*- coding: utf-8 -*-
"""
生成 DRAGON-AI 桌面端应用图标（build/icon.ico / icon.png / icon@1024.png）。

品牌图全项目统一为仓根 logo.png（与 README / web favicon / 窗口内 BrandMark 同一张）。
本脚本不再程序化画龙鳞，只做「中心方裁 + 多尺寸导出」：品牌图非正方形，
拉伸会变形 DR，故方裁；多尺寸内嵌 ICO，任务栏/资源管理器/标题栏各取所需不发虚。

纯依赖 Pillow。直接运行即可：
    python scripts/gen_app_icon.py
生成物签好后再跑 npm run dist / build_win.py，electron-builder 会取 build/icon.ico。
"""
from __future__ import annotations

import os

from PIL import Image

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
SRC = os.path.join(ROOT, "logo.png")


def square_master(size: int) -> Image.Image:
    img = Image.open(SRC).convert("RGBA")
    w, h = img.size
    side = min(w, h)
    img = img.crop(((w - side) // 2, (h - side) // 2, (w + side) // 2, (h + side) // 2))
    return img.resize((size, size), Image.LANCZOS)


def main() -> None:
    out_dir = os.path.join(ROOT, "build")
    os.makedirs(out_dir, exist_ok=True)

    master = square_master(512)
    master.save(os.path.join(out_dir, "icon.png"))
    # 多尺寸内嵌，Windows 任务栏/资源管理器/标题栏各取所需，缺尺寸才缩放不发虚
    master.save(os.path.join(out_dir, "icon.ico"), format="ICO",
                sizes=[(16, 16), (24, 24), (32, 32), (48, 48), (64, 64),
                       (128, 128), (256, 256)])
    square_master(1024).save(os.path.join(out_dir, "icon@1024.png"))

    print("已生成：")
    for f in ("icon.ico", "icon.png", "icon@1024.png"):
        p = os.path.join(out_dir, f)
        print(f"  {p}  ({os.path.getsize(p)} bytes)")
    # 自检：DR 是亮银白字，应占画面一小块但确实存在；全透明或整幅亮都说明裁错了
    px = master.load()
    bright = sum(1 for y in range(0, 512, 4) for x in range(0, 512, 4)
                 if px[x, y][3] > 200 and min(px[x, y][:3]) > 140)
    ratio = bright / (128 * 128)
    ok = 0.03 < ratio < 0.6
    print(f"像素自检: 亮银白占比 {ratio:.2%}", "OK" if ok else "疑似异常")
    assert ok


if __name__ == "__main__":
    main()
