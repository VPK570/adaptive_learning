/** The V of Vbook: a book falling open, drawn in one highlighter stroke. */
export default function Logo({ size = 32 }: { size?: number }) {
  return (
    <svg width={size} height={size} viewBox="0 0 32 32" fill="none" aria-hidden="true">
      <path
        d="M4 7.500c5.200 0 9.500 4.200 12 16.500C18.500 11.700 22.800 7.500 28 7.500"
        stroke="#ffe45c" strokeWidth="5.500" strokeLinecap="round" strokeLinejoin="round"
      />
    </svg>
  );
}
