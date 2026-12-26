import React from 'react';
import {
  File, FileCode2, FileText, Film, Globe, Image as ImageIcon, Music, PenTool,
  Presentation, Shapes, Table2, Workflow, type LucideIcon,
} from 'lucide-react';
import { artifactExt, artifactFormat, type ArtifactFormat } from '../../api/client';

/**
 * 交付物文件类型图标：按格式分派并带主题色，对齐 WorkBuddy 工作台标签与产物卡片的
 * 视觉分组（代码/文档/表格/演示/图表/媒体一眼可分）。
 */
const ICON_BY_FORMAT: Record<ArtifactFormat, LucideIcon> = {
  image: ImageIcon,
  video: Film,
  audio: Music,
  pdf: FileText,
  docx: FileText,
  sheet: Table2,
  pptx: Presentation,
  markdown: FileCode2,
  html: Globe,
  code: FileCode2,
  text: FileText,
  drawio: Workflow,
  excalidraw: PenTool,
  miora: Shapes,
  other: File,
};

const TONE_BY_FORMAT: Record<ArtifactFormat, string> = {
  image: 'ft-image',
  video: 'ft-video',
  audio: 'ft-audio',
  pdf: 'ft-pdf',
  docx: 'ft-docx',
  sheet: 'ft-sheet',
  pptx: 'ft-pptx',
  markdown: 'ft-markdown',
  html: 'ft-html',
  code: 'ft-code',
  text: 'ft-text',
  drawio: 'ft-diagram',
  excalidraw: 'ft-diagram',
  miora: 'ft-diagram',
  other: 'ft-other',
};

export function fileTypeTone(nameOrPath = ''): string {
  return TONE_BY_FORMAT[artifactFormat(nameOrPath)];
}

export default function FileTypeIcon({ name, path, size = 14, className = '' }: {
  name?: string;
  path?: string;
  size?: number;
  className?: string;
}) {
  const target = name || path || '';
  const format = artifactFormat(target);
  const Icon = ICON_BY_FORMAT[format];
  return (
    <span className={`ft-icon ${TONE_BY_FORMAT[format]} ${className}`} data-ext={artifactExt(target) || undefined}>
      <Icon size={size} />
    </span>
  );
}
