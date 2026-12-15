import type { TFunction } from 'i18next';

const CROP_REASON_RE = /^裁掉 ([\d.]+)% 面积(，含页码)?$/;

/**
 * sidecar 返回的裁切原因目前是中文固定句式；识别它并交给 i18n，
 * 未知格式则原样透传（属于后端数据）。
 */
export function formatCropReason(reason: string, t: TFunction): string {
  if (!reason) return '';
  const match = CROP_REASON_RE.exec(reason);
  if (!match) return reason;
  const percent = match[1] ?? '';
  return match[2]
    ? t('preview.crop.removedWithPageNumbers', { percent })
    : t('preview.crop.removed', { percent });
}
