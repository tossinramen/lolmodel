import NbaBoard from './NbaBoard.jsx';
import './styles.css';

export default function NbaPage({ src = '/board.json' }: { src?: string }) {
  return (
    <div className="nba-root">
      <NbaBoard src={src} />
    </div>
  );
}
