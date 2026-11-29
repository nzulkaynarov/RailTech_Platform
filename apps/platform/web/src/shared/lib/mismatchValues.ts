/** СОПОСТ-1: числа расхождения приходят строкой с точкой («7.5», «5/7.5») — показываем в формате языка интерфейса. */
export function formatMismatchValues(raw: string, qty: (value: string) => string): string {
  return raw
    .split("/")
    .map((part) => qty(part))
    .join("/");
}
