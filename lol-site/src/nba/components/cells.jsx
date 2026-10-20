// Three bands rather than a two-armed diverging scale: under 50% is red,
// 50-65% amber, 65%+ green, each deepening as it moves away from 50. The tone
// and its opacity live in CSS; this only picks the band.
export const heatStep = p =>
  p == null ? "y1"
    : p >= 0.90 ? "g4" : p >= 0.81 ? "g3" : p >= 0.73 ? "g2" : p >= 0.65 ? "g1"
    : p >= 0.57 ? "y2" : p >= 0.50 ? "y1"
    : p >= 0.43 ? "r1" : p >= 0.35 ? "r2" : p >= 0.27 ? "r3" : "r4";

/** Thin bar under the value, with a tick at the 50% baseline. */
function Meter({ p }) {
  return (
    <span className="meter" aria-hidden="true">
      <span className="fill" style={{ width: `${Math.max(1.5, p * 100)}%` }} />
      <span className="base" />
    </span>
  );
}

export function HeatCell({ a }) {
  if (!a.n) return <td className="heat"><span className="dim">—</span></td>;
  return (
    <td className={`heat ${heatStep(a.p)}`} title={`${a.h} of ${a.n}`}>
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

export function MatchupCell({ D, r, side, onOpen }) {
  if (!r.opp) return <td className="mu"><span className="dim">—</span></td>;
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
    ? `${r.opp} allows ${allowed} ${D.cats[r.cat]} per game to ${GROUP_NAME[D.players[r.pid].g]} (rank ${rank}/30, 30 = most allowed)`
    : "";
  return (
    <td className={`mu ${step} clickable`} title={tip} onClick={onOpen}>
      <b>{at}{r.opp}</b>
      <small>{rank ? `Rank ${rank}` : ""}</small>
    </td>
  );
}
