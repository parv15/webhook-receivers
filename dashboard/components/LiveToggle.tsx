'use client';

export function LiveToggle({ paused, onToggle }: { paused: boolean; onToggle: () => void }) {
  return (
    <button type="button" className={`live-toggle ${paused ? 'paused' : ''}`} aria-pressed={paused} onClick={onToggle}>
      <span className="dot" aria-hidden="true" />
      <span>{paused ? 'Paused' : 'Live'}</span>
      <span className="act">{paused ? 'Resume' : 'Pause'}</span>
    </button>
  );
}
