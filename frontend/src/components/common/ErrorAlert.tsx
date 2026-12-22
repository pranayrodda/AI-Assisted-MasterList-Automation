export function ErrorAlert({
  message,
  onRetry,
  title = 'Something went wrong',
}: {
  message: string;
  onRetry?: () => void;
  title?: string;
}) {
  return (
    <div role="alert" className="rounded-lg border border-red-200 bg-red-50 p-4 text-sm text-red-800">
      <div className="flex flex-wrap items-start justify-between gap-3">
        <div>
          <p className="font-semibold">{title}</p>
          <p className="mt-1 break-words">{message}</p>
        </div>
        {onRetry ? (
          <button type="button" onClick={onRetry} className="btn btn-sm border-red-300 bg-white text-red-700 hover:bg-red-100">
            Retry
          </button>
        ) : null}
      </div>
    </div>
  );
}
