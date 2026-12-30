import { useId, useMemo, useRef, useState, type KeyboardEvent } from 'react';
import { useTranslation } from 'react-i18next';
import { useQuery } from '@tanstack/react-query';
import { Check, ChevronDown } from 'lucide-react';

import { getPortalCountries } from '@/api/portal';
import { Button } from '@/components/ui/button';
import { Input } from '@/components/ui/input';
import { Popover, PopoverContent, PopoverTrigger } from '@/components/ui/popover';
import { localeFor } from '@/i18n/locales';
import { COUNTRIES, findCountry } from '@/lib/countries';
import { cn } from '@/lib/utils';

interface Option {
  code: string;
  label: string;
  /** Названия на всех языках и код: «India» находится и в русском интерфейсе */
  search: string;
}

/**
 * Выбор страны из справочника ERP (`GET /countries`) с поиском, названия — на языке посетителя (COUNTRY-LIST-1).
 * Пока справочник не пришёл или не загрузился — страны с известными форматами номеров.
 */
export function CountryPicker({ id, value, onChange }: { id: string; value: string; onChange: (code: string) => void }) {
  const { t, i18n } = useTranslation();
  // `en-IN` браузера — тоже английский: сравнивается язык интерфейса, а не код браузера
  const language = localeFor(i18n.resolvedLanguage ?? i18n.language).code;
  const listId = useId();
  const [open, setOpen] = useState(false);
  const [query, setQuery] = useState('');
  const [active, setActive] = useState(0);
  const list = useRef<HTMLUListElement>(null);
  const countries = useQuery({ queryKey: ['countries'], queryFn: getPortalCountries, staleTime: Infinity });

  const options = useMemo<Option[]>(() => {
    const rows =
      countries.data ?? COUNTRIES.map((c) => ({ code: c.code, name: c.name, name_uz: undefined, name_en: undefined }));
    const known = (code: string) => {
      const place = COUNTRIES.findIndex((c) => c.code === code);
      return place < 0 ? COUNTRIES.length : place;
    };
    const labelled = rows.map((row) => {
      const own = language === 'en' ? row.name_en : language === 'uz' ? row.name_uz : row.name;
      const { phoneCode } = findCountry(row.code);
      return {
        code: row.code,
        label: phoneCode ? `${own || row.name} (${phoneCode})` : own || row.name,
        search: [row.name, row.name_uz, row.name_en, row.code, phoneCode].join(' ').toLowerCase(),
      };
    });
    // Частые страны — первыми, остальные — по алфавиту языка посетителя
    return labelled.sort((a, b) => known(a.code) - known(b.code) || a.label.localeCompare(b.label, language));
  }, [countries.data, language]);

  const wanted = query.trim().toLowerCase();
  const shown = wanted ? options.filter((option) => option.search.includes(wanted)) : options;
  const selected = options.find((option) => option.code === value);
  const optionId = (index: number) => `${listId}-${index}`;

  const move = (index: number) => {
    const next = Math.max(0, Math.min(index, shown.length - 1));
    setActive(next);
    list.current?.children[next]?.scrollIntoView?.({ block: 'nearest' });
  };
  const toggle = (next: boolean) => {
    setOpen(next);
    setQuery('');
    setActive(Math.max(0, options.findIndex((option) => option.code === value)));
  };
  const pick = (code: string) => {
    onChange(code);
    toggle(false);
  };
  const onKeyDown = (event: KeyboardEvent) => {
    if (event.key === 'ArrowDown') move(active + 1);
    else if (event.key === 'ArrowUp') move(active - 1);
    else if (event.key === 'Enter') {
      if (shown[active]) pick(shown[active].code);
    } else return;
    event.preventDefault();
  };

  return (
    <Popover open={open} onOpenChange={toggle}>
      <PopoverTrigger asChild>
        <Button
          id={id}
          type="button"
          variant="outline"
          aria-describedby={`${id}-value`}
          className="w-full justify-between px-3 font-normal"
        >
          <span id={`${id}-value`} className="truncate">{selected?.label ?? t('countryMask.countryPlaceholder')}</span>
          <ChevronDown className="size-4 shrink-0 opacity-50" aria-hidden="true" />
        </Button>
      </PopoverTrigger>
      <PopoverContent
        align="start"
        aria-label={t('countryMask.country')}
        className="flex w-(--radix-popover-trigger-width) flex-col gap-2 p-2"
        onOpenAutoFocus={() => requestAnimationFrame(() => move(active))}
      >
        <Input
          role="combobox"
          aria-label={t('countryMask.search')}
          aria-expanded
          aria-controls={listId}
          aria-activedescendant={shown[active] ? optionId(active) : undefined}
          aria-autocomplete="list"
          autoComplete="off"
          placeholder={t('countryMask.search')}
          value={query}
          onChange={(event) => {
            setQuery(event.target.value);
            setActive(0);
          }}
          onKeyDown={onKeyDown}
        />
        <ul
          ref={list}
          id={listId}
          role="listbox"
          tabIndex={-1}
          aria-label={t('countryMask.country')}
          className="max-h-64 overflow-y-auto"
        >
          {shown.map((option, index) => (
            <li
              key={option.code}
              id={optionId(index)}
              role="option"
              aria-selected={option.code === value}
              className={cn(
                'flex min-h-10 cursor-pointer items-center justify-between gap-2 rounded-sm px-2 py-2',
                index === active && 'bg-accent text-accent-foreground',
              )}
              onMouseMove={() => setActive(index)}
              onClick={() => pick(option.code)}
            >
              {option.label}
              {option.code === value ? <Check className="size-4 shrink-0" aria-hidden="true" /> : null}
            </li>
          ))}
        </ul>
        {shown.length === 0 ? (
          <p role="status" className="px-2 py-1 text-muted-foreground">
            {t('countryMask.notFound')}
          </p>
        ) : null}
        {countries.isError ? (
          <div role="alert" className="flex flex-wrap items-center gap-2 px-2 text-muted-foreground">
            {t('countryMask.loadFailed')}
            <Button type="button" size="sm" variant="outline" onClick={() => void countries.refetch()}>
              {t('common.retry')}
            </Button>
          </div>
        ) : null}
      </PopoverContent>
    </Popover>
  );
}
