import { Fragment } from "react";

export function PropTable({ rows, columns, ctx, sort, onSort, openKey, onOpen, onScroll, emptyText }) {
  return (
    <div className="wrap" onScroll={onScroll}>
      <table>
        <thead>
          <tr>
            {columns.map(c => (
              <th key={c.k} title={c.title} className={c.nosort ? "nosort" : ""} onClick={() => !c.nosort && onSort(c.k)}>
                {c.l}
                {sort.k === c.k && <span className="arr">{sort.dir < 0 ? "↓" : "↑"}</span>}
              </th>
            ))}
          </tr>
        </thead>
        <tbody>
          {rows.length === 0 && (
            <tr><td colSpan={columns.length} className="empty">{emptyText}</td></tr>
          )}
          {rows.map(r => (
            <Fragment key={r.key}>
              <tr className={`row${openKey === r.key ? " open" : ""}`} onClick={() => onOpen(r.key)}>
                {columns.map(c => <Fragment key={c.k}>{c.td(r, ctx)}</Fragment>)}
              </tr>
            </Fragment>
          ))}
        </tbody>
      </table>
    </div>
  );
}
