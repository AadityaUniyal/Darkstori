/**
 * The Darkstori mark: a shelf price tag with its punched hole, tilted the way
 * a markdown sticker sits. Drawn in currentColor so it prints in ink on paper
 * and in paper on ink; the sticker dot is the one fixed colour.
 */
export function LogoMark({ size = 32, className = '' }) {
  return (
    <svg
      width={size}
      height={size}
      viewBox="0 0 32 32"
      fill="none"
      className={className}
      role="img"
      aria-label="Darkstori"
    >
      <g transform="rotate(-12 16 16)">
        <path
          d="M9 5h14a2 2 0 0 1 2 2v14.2a2 2 0 0 1-.6 1.4l-6.9 6.8a1.6 1.6 0 0 1-2.2 0l-6.9-6.8A2 2 0 0 1 7 21.2V7a2 2 0 0 1 2-2Z"
          fill="currentColor"
        />
        <circle cx="16" cy="11" r="2.4" fill="#FFD23F" />
        <path d="M11.5 17.5h9M11.5 21h6" stroke="#FFD23F" strokeWidth="1.6" strokeLinecap="square" />
      </g>
    </svg>
  );
}

export function Wordmark({ size = 32, subtitle, className = '' }) {
  return (
    <span className={`inline-flex items-center gap-2 text-foreground ${className}`}>
      <LogoMark size={size} />
      <span className="leading-none">
        <span className="block font-sign font-black uppercase tracking-[0.02em]" style={{ fontSize: size * 0.72 }}>
          Darkstori
        </span>
        {subtitle && <span className="eyebrow mt-1 block !text-[10px]">{subtitle}</span>}
      </span>
    </span>
  );
}

export default Wordmark;
