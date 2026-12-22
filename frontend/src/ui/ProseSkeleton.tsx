/** Loading placeholder shaped like a page of prose. */
export default function ProseSkeleton({ lines = 7 }: { lines?: number }) {
  const widths = [92, 100, 86, 97, 74, 100, 63, 88, 95, 52];
  return (
    <div className="flex max-w-[68ch] flex-col gap-3" role="status" aria-label="Loading">
      <div className="skeleton mb-3 h-7 w-[55%]" />
      {Array.from({ length: lines }).map((_, i) => (
        <div key={i} className="skeleton h-3.5" style={{ width: `${widths[i % widths.length]}%` }} />
      ))}
    </div>
  );
}
