/** Ссылка на строку архива: панель импорта открыта (`?import=<id>&panel=open`). */
export function importPath(id: string): string {
  return `/eds/imports?import=${encodeURIComponent(id)}&panel=open`;
}
