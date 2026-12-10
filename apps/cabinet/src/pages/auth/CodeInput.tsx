import { useRef, type ClipboardEvent, type KeyboardEvent } from 'react';
import { useTranslation } from 'react-i18next';

import { cn } from '@/lib/utils';
import { CODE_LENGTH, codeDigits } from './loginCode';

/**
 * Код из письма в шесть ячеек: цифровая клавиатура, вставка целого кода заполняет все ячейки, ввод идёт вперёд,
 * Backspace — назад. Значение — одна строка из цифр; `autocomplete="one-time-code"` у первой ячейки подставляет код
 * с телефона (браузер кладёт его целиком — разбираем так же, как вставку).
 */
export function CodeInput({
  value,
  onChange,
  legend,
  invalid,
  describedBy,
}: {
  value: string;
  onChange: (next: string) => void;
  legend: string;
  invalid?: boolean;
  describedBy?: string;
}) {
  const { t } = useTranslation();
  const refs = useRef<Array<HTMLInputElement | null>>([]);
  const focus = (index: number) => refs.current[Math.min(Math.max(index, 0), CODE_LENGTH - 1)]?.focus();

  /** Кладёт цифры, начиная с ячейки `index` (не дальше первой пустой), и ставит курсор за последней. */
  const fill = (index: number, raw: string) => {
    const digits = codeDigits(raw);
    if (!digits) return;
    const at = Math.min(index, value.length);
    onChange(codeDigits(value.slice(0, at) + digits + value.slice(at + digits.length)));
    focus(at + digits.length);
  };

  const onKeyDown = (index: number, event: KeyboardEvent<HTMLInputElement>) => {
    if (event.key === 'Backspace' && !event.currentTarget.value) {
      event.preventDefault();
      onChange(value.slice(0, Math.max(0, index - 1)) + value.slice(index));
      focus(index - 1);
    } else if (event.key === 'ArrowLeft') focus(index - 1);
    else if (event.key === 'ArrowRight') focus(index + 1);
  };

  const onPaste = (index: number, event: ClipboardEvent<HTMLInputElement>) => {
    event.preventDefault();
    fill(index, event.clipboardData.getData('text'));
  };

  return (
    <fieldset className="flex flex-col gap-2">
      <legend className="mb-2 text-sm leading-none font-medium">{legend}</legend>
      <div className="grid grid-cols-6 gap-2">
        {Array.from({ length: CODE_LENGTH }, (_, index) => (
          <input
            key={index}
            ref={(node) => {
              refs.current[index] = node;
            }}
            type="text"
            inputMode="numeric"
            autoComplete={index === 0 ? 'one-time-code' : 'off'}
            maxLength={index === 0 ? CODE_LENGTH : 1}
            aria-label={t('auth.code.digit', { n: index + 1 })}
            aria-invalid={invalid || undefined}
            aria-describedby={describedBy}
            value={value[index] ?? ''}
            onChange={(event) => {
              const digits = codeDigits(event.target.value);
              if (!digits) {
                if (!event.target.value) onChange(value.slice(0, index) + value.slice(index + 1));
                return;
              }
              fill(index, digits);
            }}
            onKeyDown={(event) => onKeyDown(index, event)}
            onPaste={(event) => onPaste(index, event)}
            onFocus={(event) => event.currentTarget.select()}
            className={cn(
              'h-[52px] w-full min-w-0 rounded-md border border-input bg-transparent text-center text-2xl tabular-nums shadow-xs outline-none',
              'focus-visible:border-ring focus-visible:ring-[3px] focus-visible:ring-ring/50',
              'aria-invalid:border-destructive aria-invalid:ring-destructive/20',
            )}
          />
        ))}
      </div>
    </fieldset>
  );
}
