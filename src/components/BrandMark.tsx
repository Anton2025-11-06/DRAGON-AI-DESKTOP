import logoUrl from '../../logo.png';

/**
 * DRAGON-AI 品牌徽标：全项目统一用 logo.png（与 README / web favicon / 应用图标同一张）。
 *
 * 原先是内联 SVG 龙鳞，跟 gen_app_icon.py 各画各的；现在直接引品牌真图，
 * 「窗口里看到的」和「任务栏 / 安装包」天然是同一枚。尺寸可传，圆角随尺寸走
 * （真图本身是满幅深色方图，裁圆角只是为了贴合标题栏的小尺寸）。
 */
export default function BrandMark({ size = 26 }: { size?: number }) {
  return (
    <img className="brand-mark-svg" src={logoUrl} width={size} height={size}
      alt="DRAGON-AI" draggable={false}
      style={{ borderRadius: Math.max(4, Math.round(size * 0.27)), objectFit: 'cover' }} />
  );
}
