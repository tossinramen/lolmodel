import { useState, type ReactNode } from 'react';
import { C, UNIT_USD, draftUnits } from './shared';

/** Recommended bet from the draft-only model, shown once all ten champions are picked. */
export default function UnitsStrip({
  pBlue, blueTeam, redTeam, complete, picks, gameLabel, children,
}: {
  pBlue: number | null;          // draft-only P(blue wins), 0..1
  blueTeam?: string;
  redTeam?: string;
  complete: boolean;             // all 10 picks in
  picks?: number;                // how many picks so far (for the waiting message)
  gameLabel?: string;            // e.g. "Game 2, series 1-0"
  children?: ReactNode;          // optional controls (series inputs on the Draft page)
}) {
  const [copied, setCopied] = useState(false);
  const rec = pBlue != null && complete ? draftUnits(pBlue) : null;
  const name = (side: 'blue' | 'red') =>
    (side === 'blue' ? blueTeam : redTeam)?.trim() || (side === 'blue' ? 'Blue side' : 'Red side');
  const color = rec?.side === 'blue' ? C.blueBright : C.redBright;

  const slip = rec
    ? [`LoL bet: ${name(rec.side)} to win${gameLabel ? ` (${gameLabel})` : ''}`,
       `${rec.units}u ($${(rec.units * UNIT_USD).toLocaleString()})`,
       `${name('blue')} vs ${name('red')} | draft model ${(100 * rec.conf).toFixed(1)}% ${name(rec.side)}`].join('\n')
    : '';
  const copy = () => {
    try {
      navigator.clipboard?.writeText(slip).then(() => {
        setCopied(true);
        window.setTimeout(() => setCopied(false), 1500);
      }).catch(() => {});
    } catch { /* clipboard unavailable */ }
  };

  return (
    <div
      title="Units from the draft-only model's confidence in its pick: 50-55% 1u, 55-60% 2u, 60-65% 3u, 65-70% 4u, 70%+ 5u (1u = $1,000). Backtested on 711 priced games in 2026: +6.0% per unit staked."
      style={{ display: 'flex', alignItems: 'center', justifyContent: 'center', gap: '18px', flexWrap: 'wrap',
               padding: '8px 16px', backgroundColor: C.bgPanel, borderBottom: `1px solid ${C.border}`,
               fontSize: '11px', letterSpacing: '1.5px', color: C.textMid }}>
      {children}
      {rec ? (
        <>
          <span>
            RECOMMENDED BET{' '}
            <span style={{ color, fontWeight: 700, fontSize: '13px' }}>{name(rec.side).toUpperCase()}</span>
          </span>
          <span style={{ display: 'inline-flex', gap: '3px' }} aria-label={`${rec.units} of 5 units`}>
            {[1, 2, 3, 4, 5].map((i) => (
              <span key={i} style={{ width: '10px', height: '10px', borderRadius: '2px',
                                     backgroundColor: i <= rec.units ? color : C.border }} />
            ))}
          </span>
          <span>
            <span style={{ color: C.goldBright, fontWeight: 700, fontSize: '13px' }}>{rec.units}u</span>
            <span style={{ color: C.textDim }}> · ${(rec.units * UNIT_USD).toLocaleString()} · draft {(100 * rec.conf).toFixed(1)}%</span>
          </span>
          <span onClick={copy} role="button"
            style={{ cursor: 'pointer', border: `1px solid ${C.border}`, borderRadius: '2px', padding: '4px 10px',
                     backgroundColor: C.bgSlot, color: copied ? C.goldBright : C.textMid, fontWeight: 700, fontSize: '10px' }}>
            {copied ? 'COPIED' : 'COPY BETSLIP'}
          </span>
        </>
      ) : (
        <span style={{ color: C.textDim }}>
          RECOMMENDED UNITS APPEAR WHEN THE DRAFT IS FINISHED{picks != null ? ` (${picks}/10 PICKS)` : ''}
        </span>
      )}
    </div>
  );
}
