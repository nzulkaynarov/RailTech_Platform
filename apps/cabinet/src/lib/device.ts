/**
 * Readable device name from a session User-Agent («Chrome · Linux»). Only the browser and the system are recognised;
 * `null` means neither was, and the screen says «Unknown device» instead of showing the raw string.
 */
const BROWSERS: ReadonlyArray<[RegExp, string]> = [
  // order matters: Chromium-based browsers also mention Chrome and Safari
  [/Edg(e|A|iOS)?\//, 'Edge'],
  [/OPR\/|Opera/, 'Opera'],
  [/YaBrowser\//, 'Yandex Browser'],
  [/SamsungBrowser\//, 'Samsung Internet'],
  [/Firefox\/|FxiOS\//, 'Firefox'],
  [/(Chrome|CriOS|Chromium)[/ ]/, 'Chrome'],
  [/Safari/, 'Safari'],
];

const SYSTEMS: ReadonlyArray<[RegExp, string]> = [
  // iOS and Android also mention Mac OS X and Linux
  [/iPhone/, 'iPhone'],
  [/iPad/, 'iPad'],
  [/Android/, 'Android'],
  [/Windows/, 'Windows'],
  [/Mac OS X|Macintosh|macOS/, 'macOS'],
  [/CrOS/, 'ChromeOS'],
  [/Linux/, 'Linux'],
];

export function deviceName(userAgent: string | null | undefined): string | null {
  const find = (rules: ReadonlyArray<[RegExp, string]>) => rules.find(([pattern]) => pattern.test(userAgent ?? ''))?.[1];
  const parts = [find(BROWSERS), find(SYSTEMS)].filter(Boolean);
  return parts.length ? parts.join(' · ') : null;
}
