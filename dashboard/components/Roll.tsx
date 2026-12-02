import type { ButtonHTMLAttributes, CSSProperties } from 'react';

export const cssVars = (vars: Record<`--${string}`, string | number>): CSSProperties => vars as CSSProperties;

function Roll({ text }: { text: string }) {
  return (
    <span className="roll" aria-hidden="true">
      {[...text].map((char, i) => (
        // biome-ignore lint/suspicious/noArrayIndexKey: characters repeat and the list never reorders
        <span key={i} className="c" data-c={char} style={cssVars({ '--i': i })}>
          {char}
        </span>
      ))}
    </span>
  );
}

type ButtonProps = Omit<ButtonHTMLAttributes<HTMLButtonElement>, 'children'> & { text: string };

export function RollButton({ text, className = '', type = 'button', ...rest }: ButtonProps) {
  return (
    <button aria-label={text} {...rest} type={type} className={`btn ${className}`.trim()}>
      <Roll text={text} />
    </button>
  );
}
