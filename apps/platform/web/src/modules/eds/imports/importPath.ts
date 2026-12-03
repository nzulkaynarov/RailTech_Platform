/** Ссылка на строку архива: панель импорта открыта (`?import=<id>&panel=open`). */
export function importPath(id: string): string {
  return `/eds/imports?import=${encodeURIComponent(id)}&panel=open`;
}

/** Окно проверки импорта (`?review=<id>`): незаконченный — правка, завершённый и отменённый — только просмотр. */
export function reviewPath(id: string): string {
  return `/eds/imports?review=${encodeURIComponent(id)}`;
}
