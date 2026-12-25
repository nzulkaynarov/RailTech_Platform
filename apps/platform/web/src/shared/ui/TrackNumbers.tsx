/** Трек-номера через запятую: номер переносится на строку целиком и не рвётся по дефису. */
export function TrackNumbers({ values }: { values: readonly (string | null | undefined)[] }) {
  const tracks = [...new Set(values)].filter((value): value is string => Boolean(value));
  if (tracks.length === 0) return null;
  return (
    <span>
      {tracks.map((track, index) => (
        <span key={track}>
          <span className="pf-track">
            {track}
            {index < tracks.length - 1 ? "," : ""}
          </span>
          {index < tracks.length - 1 ? " " : ""}
        </span>
      ))}
    </span>
  );
}
