export function LogoMark({ size = 40, className }: { size?: number; className?: string }) {
  return (
    <svg
      width={size}
      height={size}
      viewBox="0 0 48 48"
      className={className}
      role="img"
      aria-label="Midnight Pressing Room"
    >
      <circle cx="22" cy="26" r="20" fill="none" stroke="currentColor" strokeWidth="2.2" />
      <circle cx="22" cy="26" r="15.5" fill="none" stroke="currentColor" strokeWidth="1.1" opacity="0.5" />
      <circle cx="22" cy="26" r="11.5" fill="none" stroke="currentColor" strokeWidth="1.1" opacity="0.32" />
      <circle cx="22" cy="26" r="7" fill="var(--logo-accent, #ff4b26)" />
      <circle cx="22" cy="26" r="1.9" fill="var(--logo-hole, #0e0c0b)" />
      <g fill="currentColor">
        <rect x="33" y="5" width="4" height="4" />
        <rect x="33" y="9" width="4" height="4" />
        <rect x="33" y="13" width="4" height="4" />
        <rect x="33" y="17" width="4" height="4" />
        <rect x="33" y="21" width="4" height="4" />
        <rect x="37" y="5" width="4" height="3.5" />
        <rect x="41" y="8.5" width="4" height="3.5" />
        <rect x="25" y="21" width="4" height="4" />
        <rect x="29" y="21" width="4" height="4" />
        <rect x="29" y="25" width="4" height="4" />
        <rect x="33" y="25" width="4" height="4" />
      </g>
      <circle cx="38" cy="38" r="2.6" fill="var(--logo-accent, #ff4b26)" />
    </svg>
  );
}
