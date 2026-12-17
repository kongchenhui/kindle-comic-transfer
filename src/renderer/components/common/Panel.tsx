import type { ReactNode } from 'react';
import { cx } from '../../utils/cx';

interface PanelProps {
  title: string;
  children: ReactNode;
  className?: string;
  /** 右侧调整面板里的分组：不单独成卡片，由外层面板统一包住。 */
  subtle?: boolean;
}

export function Panel({ title, children, subtle = false, className }: PanelProps) {
  if (subtle) {
    return (
      <section className="settings-block">
        <h3 className="settings-block-title">{title}</h3>
        {children}
      </section>
    );
  }
  return (
    <section className={cx('panel', className)}>
      <h2 className="panel-title">{title}</h2>
      {children}
    </section>
  );
}
