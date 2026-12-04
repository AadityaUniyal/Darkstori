/** @type {import('tailwindcss').Config} */
import { palette } from './src/styles/brand.js';

// Pages written before the brand system use Tailwind's stock colour names.
// They are aliased onto the brand scales so the whole app shares one identity;
// new code should use the semantic names (ink, brand, coral, amber, azure).
const legacyAliases = {
  zinc: palette.ink, slate: palette.ink, gray: palette.ink, neutral: palette.ink, stone: palette.ink,
  emerald: palette.brand, green: palette.brand, teal: palette.brand, cyan: palette.brand,
  red: palette.coral, rose: palette.coral, pink: palette.coral,
  orange: palette.amber, yellow: palette.amber, lime: palette.brand,
  sky: palette.azure, blue: palette.azure, indigo: palette.azure, violet: palette.azure,
  purple: palette.azure, fuchsia: palette.azure,
};

export default {
  darkMode: ['class'],
  content: ['./index.html', './src/**/*.{js,jsx}'],
  theme: {
    container: { center: true, padding: '2rem', screens: { '2xl': '1400px' } },
    extend: {
      colors: {
        ...legacyAliases,
        ...palette,
        border: 'hsl(var(--border))',
        input: 'hsl(var(--input))',
        ring: 'hsl(var(--ring))',
        fresh: 'hsl(var(--fresh))',
        background: 'hsl(var(--background))',
        foreground: 'hsl(var(--foreground))',
        surface: {
          DEFAULT: 'hsl(var(--card))',
          elevated: 'hsl(var(--surface-elevated))',
          hover: 'hsl(var(--surface-hover))',
          border: 'hsl(var(--border))',
        },
        primary: { DEFAULT: 'hsl(var(--primary))', foreground: 'hsl(var(--primary-foreground))' },
        secondary: { DEFAULT: 'hsl(var(--secondary))', foreground: 'hsl(var(--secondary-foreground))' },
        destructive: { DEFAULT: 'hsl(var(--destructive))', foreground: 'hsl(var(--destructive-foreground))' },
        muted: { DEFAULT: 'hsl(var(--muted))', foreground: 'hsl(var(--muted-foreground))' },
        accent: { DEFAULT: 'hsl(var(--accent))', foreground: 'hsl(var(--accent-foreground))' },
        popover: { DEFAULT: 'hsl(var(--popover))', foreground: 'hsl(var(--popover-foreground))' },
        card: { DEFAULT: 'hsl(var(--card))', foreground: 'hsl(var(--card-foreground))' },
      },
      fontFamily: {
        // Shelf-signage condensed face for prices, numbers and headlines.
        sign: ['"Big Shoulders Display"', '"Arial Narrow"', 'sans-serif'],
        display: ['"Big Shoulders Display"', '"Arial Narrow"', 'sans-serif'],
        serif: ['"Instrument Serif"', 'Georgia', 'serif'],
        sans: ['Geist', 'system-ui', '-apple-system', 'sans-serif'],
        mono: ['"Geist Mono"', 'ui-monospace', 'monospace'],
      },
      borderRadius: {
        // Labels are cut square; only pills and stickers are round.
        '3xl': '8px',
        '2xl': '6px',
        xl: '5px',
        lg: '4px',
        md: '3px',
        sm: '2px',
      },
      boxShadow: {
        // A printed label sitting on a shelf edge: a hard offset, no blur.
        label: '3px 3px 0 0 hsl(var(--foreground) / 0.9)',
        'label-sm': '2px 2px 0 0 hsl(var(--foreground) / 0.9)',
        lift: '0 1px 0 0 hsl(var(--foreground) / 0.06), 0 10px 24px -14px hsl(var(--foreground) / 0.35)',
        glow: '3px 3px 0 0 hsl(var(--foreground) / 0.9)',
      },
      transitionTimingFunction: { out: 'cubic-bezier(0.16, 1, 0.3, 1)' },
      keyframes: {
        'fade-up': { from: { opacity: 0, transform: 'translateY(8px)' }, to: { opacity: 1, transform: 'none' } },
        shimmer: { from: { backgroundPosition: '-400px 0' }, to: { backgroundPosition: '400px 0' } },
        marquee: { from: { transform: 'translateX(0)' }, to: { transform: 'translateX(-50%)' } },
        'pulse-ring': {
          '0%': { boxShadow: '0 0 0 0 rgba(20,200,168,0.5)' },
          '100%': { boxShadow: '0 0 0 10px rgba(20,200,168,0)' },
        },
      },
      animation: {
        'fade-up': 'fade-up 0.4s cubic-bezier(0.16, 1, 0.3, 1) both',
        shimmer: 'shimmer 1.4s linear infinite',
        marquee: 'marquee 38s linear infinite',
        'pulse-ring': 'pulse-ring 1.8s cubic-bezier(0.16, 1, 0.3, 1) infinite',
      },
    },
  },
  plugins: [],
};
