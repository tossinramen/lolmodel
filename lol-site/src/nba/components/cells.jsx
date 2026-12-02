// Three flat bands - red under 50%, yellow 50-65%, green 65%+. One shade per
// band on purpose: the number and the bar carry the magnitude, the colour only
// says which band it is in.
export const heatStep = p =>
  p == null ? "y" : p >= 0.65 ? "g" : p >= 0.50 ? "y" : "r";

/** Thin bar under the value, with a tick at the 50% baseline. */
function Meter({ p }) {
  return (
    <span className="meter" aria-hidden="true">
      <span className="fill" style={{ width: `${Math.max(1.5, p * 100)}%` }} />
      <span className="base" />
    </span>
  );
}

// `rest` carries attributes the table adds to every cell (data-col).
export function HeatCell({ a, onClick, ...rest }) {
  if (!a.n) return <td {...rest} className="heat"><span className="dim">—</span></td>;
  return (
    <td {...rest} className={`heat ${heatStep(a.p)}${onClick ? " clickable" : ""}`} title={onClick ? "Show these games" : `${a.h} of ${a.n}`}
      onClick={onClick}>
      <b>{Math.round(a.p * 100)}%</b>
      <small>{a.h}/{a.n}</small>
      <Meter p={a.p} />
    </td>
  );
}

export function ScoreRing({ score }) {
  if (score == null) return "—";
  // Same polarity reading as the heat cells: good / neutral / bad about the middle.
  const color = score >= 65 ? "var(--good)" : score >= 50 ? "var(--amber)" : "var(--bad)";
  return (
    <svg className="ring" width="32" height="32" viewBox="0 0 36 36" role="img" aria-label={`Score ${score}`}>
      <circle cx="18" cy="18" r="15" fill="none" stroke="var(--track)" strokeWidth="3" />
      <circle cx="18" cy="18" r="15" fill="none" stroke={color} strokeWidth="3" strokeLinecap="round"
        strokeDasharray={`${(score / 100) * 94.25} 94.25`} transform="rotate(-90 18 18)" />
      <text x="18" y="22" textAnchor="middle">{score}</text>
    </svg>
  );
}

const GROUP_NAME = { G: "guards", F: "forwards", C: "centers" };

export function MatchupCell({ D, r, side, onOpen, ...rest }) {
  if (!r.opp) return <td {...rest} className="mu"><span className="dim">—</span></td>;
  const { rank, allowed } = r.c;
  const g = D.gamesById[r.game];
  const at = g && g.home === r.opp ? "@ " : "vs ";
  // Rank 1..30 (1 = allows least) read from our side, then pulled toward the
  // middle so a matchup never shouts as loudly as a 90% hit rate does.
  let step = "mid";
  if (rank) {
    const allows = (rank - 1) / 29;
    const forUs = side === "over" ? allows : 1 - allows;
    step = heatStep(0.5 + (forUs - 0.5) * 0.55);
  }
  const tip = rank
    ? `${r.opp} allows ${allowed} ${D.cats[r.cat]} per game to ${GROUP_NAME[D.players[r.pid].g]} (rank ${rank}/30, 1 = allows the least, 30 = the most). Colour is for this row's side: green = good for the ${side}, red = bad for the ${side}.`
    : "";
  return (
    <td {...rest} className={`mu ${step} clickable`} title={tip} onClick={onOpen}>
      <b>{at}{r.opp}</b>
      <small>{rank ? `Rank ${rank} · ${rank >= 21 ? "allows a lot" : rank <= 10 ? "allows little" : "average"}` : ""}</small>
    </td>
  );
}
