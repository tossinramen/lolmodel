// A hit rate is polarity around 50%, so colour encodes ONLY which side of that
// baseline the value falls on; the meter's width carries the magnitude.
// Colouring the magnitude as well would double-encode what the bar already
// shows, which is what made the old five-step fills blur into each other.
const NEUTRAL_BAND = 0.03;

const tone = p =>
  p == null ? "mid"
    : p >= 0.5 + NEUTRAL_BAND ? "good"
    : p <= 0.5 - NEUTRAL_BAND ? "bad"
    : "mid";

/** Value + sample size + a thin meter with a tick at the 50% baseline, so the
    side of the baseline reads from the bar as well as from the colour. */
function Meter({ p }) {
  return (
    <span className="meter" aria-hidden="true">
      <span className={`fill ${tone(p)}`} style={{ width: `${Math.max(1.5, p * 100)}%` }} />
      <span className="base" />
    </span>
  );
}

export function HeatCell({ a }) {
  if (!a.n) return <td className="heat"><span className="dim">—</span></td>;
  return (
    <td className="heat" title={`${a.h} of ${a.n}`}>
      <b>{Math.round(a.p * 100)}%</b>
      <small>{a.h}/{a.n}</small>
      <Meter p={a.p} />
    </td>
  );
}

export function ScoreRing({ score }) {
  if (score == null) return "—";
  // Same polarity reading as the heat cells: good / neutral / bad about the middle.
  const color = score >= 60 ? "var(--good)" : score >= 45 ? "var(--mid)" : "var(--bad)";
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

export function MatchupCell({ D, r, side }) {
  if (!r.opp) return <td className="mu"><span className="dim">—</span></td>;
  const { rank, allowed } = r.c;
  const g = D.gamesById[r.game];
  const at = g && g.home === r.opp ? "@ " : "vs ";
  // A dot carries the tone; the text stays in ink rather than wearing the data
  // colour, and the cell keeps the table surface instead of a saturated block.
  let dot = "mid";
  if (rank) {
    const good = side === "over" ? rank >= 21 : rank <= 10;
    const bad = side === "over" ? rank <= 10 : rank >= 21;
    dot = good ? "good" : bad ? "bad" : "mid";
  }
  const tip = rank
    ? `${r.opp} allows ${allowed} ${D.cats[r.cat]} per game to ${GROUP_NAME[D.players[r.pid].g]} (rank ${rank}/30, 30 = most allowed)`
    : "";
  return (
    <td className="mu" title={tip}>
      <b>{at}{r.opp}</b>
      <small>
        {rank ? <><span className={`dot ${dot}`} aria-hidden="true" />{`Rank ${rank}`}</> : ""}
      </small>
    </td>
  );
}
