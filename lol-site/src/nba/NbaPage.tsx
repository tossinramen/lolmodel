// Mount point for the NBA prop board, which came from the standalone
// nba-player-stats app. Everything under src/nba/ is that app's own JSX, left
// as-is so it stays easy to diff against its history; this wrapper supplies the
// `.nba-root` element its (now scoped) stylesheet hangs off, and the stylesheet
// import that used to live in its main.jsx.
import NbaBoard from './NbaBoard.jsx';
import './styles.css';

// The same board renders the NFL tab: everything football-specific comes from
// the meta block of /nfl_board.json (see nba/lib/sport.js).
export default function NbaPage({ src = '/board.json' }: { src?: string }) {
  return (
    <div className="nba-root">
      <NbaBoard src={src} />
    </div>
  );
}
