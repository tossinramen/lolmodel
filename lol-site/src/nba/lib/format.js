export const decimalOdds = n => {
  if (n == null || n === 0) return null;
  return n > 0 ? n / 100 + 1 : 100 / -n + 1;
};

export const fmtOdds = n => {
  const d = decimalOdds(n);
  return d == null ? "—" : d.toFixed(2);
};

export const fmt1 = n => (n == null ? "—" : (Math.round(n * 10) / 10).toFixed(1));

export const pctText = a => (a.n ? `${Math.round(a.p * 100)}% (${a.h}/${a.n})` : "");

const DOW = ["Sun", "Mon", "Tue", "Wed", "Thu", "Fri", "Sat"];

export function dateLabel(d) {
  const [y, m, day] = d.split("-").map(Number);
  return `${DOW[new Date(y, m - 1, day).getDay()]} ${m}/${day}`;
}

export function gameText(D, id) {
  const g = D.gamesById[id];
  return g ? `${g.away} @ ${g.home} ${dateLabel(g.date)} ${g.time}` : "";
}
