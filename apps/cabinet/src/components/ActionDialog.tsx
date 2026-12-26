import type { FormEvent, ReactNode } from 'react';
import { useTranslation } from 'react-i18next';
import { AlertTriangle, Loader2 } from 'lucide-react';

import { refusalText } from '@/api/errors';
import { Alert, AlertDescription } from '@/components/ui/alert';
import { Button } from '@/components/ui/button';
import {
  Dialog,
  DialogClose,
  DialogContent,
  DialogDescription,
  DialogFooter,
  DialogHeader,
  DialogTitle,
} from '@/components/ui/dialog';

/**
 * Диалог действия клиента (принять КП, подписать договор, вернуть акт…): форма с подтверждением.
 * Диалог не закрывается на ошибке — ответ ERP (409 «уже принято», «код неверен», 403…) показан
 * внутри него текстом из `apiErrors.*`, чтобы человек понял, что произошло, и мог исправить ввод.
 */
export function ActionDialog({
  open,
  onOpenChange,
  title,
  description,
  confirmLabel,
  confirmVariant = 'default',
  confirmDisabled = false,
  cancelLabel,
  pending,
  error,
  message,
  wayOut,
  onSubmit,
  children,
}: {
  open: boolean;
  onOpenChange: (open: boolean) => void;
  title: string;
  description: ReactNode;
  confirmLabel: string;
  confirmVariant?: 'default' | 'destructive';
  /** Подтвердить пока нельзя (обязательное поле диалога пусто). */
  confirmDisabled?: boolean;
  /** Подпись отказа; по умолчанию «Отмена» («Остаться», «Продолжить правку» — в вопросах о несохранённом). */
  cancelLabel?: string;
  pending: boolean;
  /** Ошибка последней попытки (ответ ERP) — показывается текстом внутри диалога. */
  error?: unknown;
  /** Своё сообщение вместо ответа ERP (проверка формы до отправки). */
  message?: string | null;
  /** Отказ, который повтором не исправить (состояние уже другое): вместо подтверждения — дорога к нему. */
  wayOut?: { label: string; onClick: () => void } | null;
  onSubmit: () => void;
  children?: ReactNode;
}) {
  const { t } = useTranslation();
  const submit = (event: FormEvent) => {
    event.preventDefault();
    // Портал диалога всплывает по дереву React: без этого отправка диалога внутри формы (бар «Компании») отправила бы и её.
    event.stopPropagation();
    if (!pending && !wayOut) onSubmit();
  };
  const problem = message || (error ? refusalText(error, t) : null);
  return (
    <Dialog open={open} onOpenChange={(next) => !pending && onOpenChange(next)}>
      <DialogContent className="flex max-h-[90dvh] flex-col gap-0 overflow-hidden p-0">
        <form onSubmit={submit} className="flex min-h-0 flex-col" noValidate>
          {/* the text and the fields scroll; the buttons (and the refusal next to them) never leave the screen */}
          <div className="flex min-h-0 flex-col gap-4 overflow-y-auto p-6 pb-4">
            {/* one left edge with the fields below at every width; the right padding keeps the close button clear */}
            <DialogHeader className="pr-8 text-left">
              <DialogTitle>{title}</DialogTitle>
              <DialogDescription>{description}</DialogDescription>
            </DialogHeader>
            {children}
          </div>
          <div className="flex shrink-0 flex-col gap-3 border-t px-6 py-4">
            {problem ? (
              <Alert variant="destructive">
                <AlertTriangle aria-hidden="true" />
                <AlertDescription>{problem}</AlertDescription>
              </Alert>
            ) : null}
            <DialogFooter>
              <DialogClose asChild>
                <Button type="button" variant="outline" disabled={pending}>
                  {cancelLabel ?? t('common.cancel')}
                </Button>
              </DialogClose>
              {wayOut ? (
                <Button type="button" onClick={wayOut.onClick}>
                  {wayOut.label}
                </Button>
              ) : (
                <Button type="submit" variant={confirmVariant} disabled={pending || confirmDisabled}>
                  {pending ? <Loader2 className="motion-safe:animate-spin" aria-hidden="true" /> : null}
                  {confirmLabel}
                </Button>
              )}
            </DialogFooter>
          </div>
        </form>
      </DialogContent>
    </Dialog>
  );
}
