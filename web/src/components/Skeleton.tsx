export function Skeleton({ className }: { className?: string }) {
  return <span className={'skeleton' + (className ? ' ' + className : '')} aria-hidden="true" />;
}

export function SkeletonList({ rows = 6 }: { rows?: number }) {
  return (
    <div className="skeleton-list" aria-hidden="true">
      {Array.from({ length: rows }).map((_, index) => (
        <div className="skeleton-row" key={index}>
          <Skeleton className="skeleton--box" />
          <Skeleton className="skeleton--sleeve" />
          <div className="skeleton-row__lines">
            <Skeleton className="skeleton--line skeleton--w60" />
            <Skeleton className="skeleton--line skeleton--w35" />
          </div>
          <Skeleton className="skeleton--pill" />
        </div>
      ))}
    </div>
  );
}
