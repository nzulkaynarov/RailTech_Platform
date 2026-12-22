import type { ReactNode } from 'react';
import type { LucideIcon } from 'lucide-react';

import { usePageTitle } from '@/hooks/usePageTitle';
import { usePageCrumb } from './shell/crumbs';

export interface PageHeaderProps {
  title: string;
  subtitle?: string | null;
  actions?: ReactNode;
  icon?: LucideIcon;
  badge?: ReactNode;
  /** Номер документа для хлебных крошек оболочки (KP-…, D-…, Z-…) — из уже загруженных данных экрана. */
  crumb?: string | null;
}

/**
 * Заголовок экрана в эстетике минимализма:
 * крупная иконка в скруглённом квадрате основного цвета (bg-primary), один h1, статус/роль, подзаголовок и действия справа.
 */
export function PageHeader({ title, subtitle, actions, icon: Icon, badge, crumb }: PageHeaderProps) {
  usePageTitle(title);
  usePageCrumb(crumb);
  return (
    <div className="mb-6 flex flex-wrap items-center justify-between gap-4 border-b border-border/60 pb-4">
      <div className="flex min-w-0 items-center gap-3.5">
        {Icon ? (
          <div className="flex size-10 shrink-0 items-center justify-center rounded-lg bg-accent text-primary">
            <Icon className="size-5" aria-hidden="true" />
          </div>
        ) : null}
        <div className="min-w-0">
          <div className="flex flex-wrap items-center gap-2">
            <h1 className="text-xl font-semibold tracking-tight text-primary break-words">{title}</h1>
            {badge}
          </div>
          {subtitle ? <p className="mt-1 text-xs text-muted-foreground break-words">{subtitle}</p> : null}
        </div>
      </div>
      {actions ? (
        // one height for the whole row; on the phone two or more actions are a column of one width
        <div
          data-slot="page-actions"
          className="flex flex-wrap items-center gap-2 max-sm:has-[>:nth-child(2)]:w-full max-sm:has-[>:nth-child(2)]:flex-col max-sm:has-[>:nth-child(2)]:items-stretch [&_[data-slot=button]]:h-9"
        >
          {actions}
        </div>
      ) : null}
    </div>
  );
}
