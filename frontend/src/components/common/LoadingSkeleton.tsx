export function LoadingSkeleton({
  rows = 4,
  label = 'Loading',
}: {
  rows?: number;
  label?: string;
}) {
  return (
    <div role="status" aria-label={label} className="space-y-3 p-4">
      <span className="sr-only">{label}</span>
      {Array.from({ length: rows }).map((_, index) => (
        <div key={index} className="animate-pulse space-y-2">
          <div className="h-4 w-1/3 rounded bg-slate-200" />
          <div className="h-10 w-full rounded bg-slate-100" />
        </div>
      ))}
    </div>
  );
}
