// Mount point for the NBA prop board, which came from the standalone
// nba-player-stats app. Everything under src/nba/ is that app's own JSX, left
// as-is so it stays easy to diff against its history; this wrapper supplies the
// `.nba-root` element its (now scoped) stylesheet hangs off, and the stylesheet
// import that used to live in its main.jsx.
import NbaBoard from './NbaBoard.jsx';
import './styles.css';

export default function NbaPage() {
  return (
    <div className="nba-root">
      <NbaBoard />
    </div>
  );
}
