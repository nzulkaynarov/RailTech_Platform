export interface RouteEntry {
  path: string;
  query: string[];
}

// `typescript` is resolved by the caller's app, not here: the source type is a parameter.
export interface Reader<Source> {
  parse(path: string): {
    source: Source;
    imports: Map<string, string>;
    dependencies: string[];
  };
  reads(entries: readonly string[]): string[];
  ownReads(path: string): Set<string>;
  resolveImport(fromFile: string, specifier: string): string | undefined;
}

export function createReader<Source>(
  ts: unknown,
  options?: { aliases?: Record<string, string>; skip?: (path: string) => boolean },
): Reader<Source>;

export function serialize(map: {
  app: string;
  generatedBy: string;
  routes: readonly RouteEntry[];
  retired: readonly string[];
}): string;
