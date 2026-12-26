/**
 * A number and its unit never break apart at a line end («14 мин.», «3 дн.», «2 МБ»): the space between them becomes a
 * non-breaking one. One rule for every interface string — the i18n post processor applies it (UI-SMALLS-2). The Platform has the same rule in its `shared/lib/units.ts`.
 */
const UNITS = [
  // ru
  "мин|минуту|минуты|минут|ч|час|часа|часов|дн|день|дня|дней|сек|секунду|секунды|секунд|шт|стр|КБ|МБ|ГБ|мс",
  // en
  "min|minute|minutes|h|hour|hours|d|day|days|sec|seconds|pcs|KB|MB|GB|ms",
  // uz
  "daq|daqiqa|soat|kun|dona|bet",
].join("|");

const PAIR = new RegExp(`(\\d) (?=(?:${UNITS})(?![\\p{L}\\p{N}_]))`, "gu");

export function keepUnits(text: string): string {
  return text.replace(PAIR, "$1\u00a0");
}
