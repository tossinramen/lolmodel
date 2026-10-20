export function Pager({ page, pages, per, total, onPage }) {
  const start = page * per;
  return (
    <footer className="pager">
      <span>{total ? `${start + 1}–${Math.min(start + per, total)} of ${total}` : "0 of 0"}</span>
      <button type="button" disabled={page === 0} onClick={() => onPage(page - 1)} aria-label="Previous page">‹</button>
      <button type="button" disabled={page >= pages - 1} onClick={() => onPage(page + 1)} aria-label="Next page">›</button>
    </footer>
  );
}
