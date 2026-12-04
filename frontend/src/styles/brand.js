/**
 * Darkstori brand palette: "cold chain".
 *
 * ink    navy neutrals: the night shift, surfaces and text
 * brand  mint teal: freshness and the cold chain; primary actions, healthy state
 * coral  expiry urgency and errors
 * amber  warnings and "act soon"
 * azure  information, links and secondary data series
 *
 * Shared by Tailwind (tailwind.config.js) and by code that needs raw colours
 * (charts, the 3D scene), so there is one source of truth.
 */
export const palette = {
  // Label paper: the app's surfaces in day mode.
  paper: {
    50: '#FCFBF7', 100: '#F5F2EA', 200: '#ECE7DA', 300: '#DED6C3', 400: '#C3B9A1',
    500: '#A39878', 600: '#7E7458', 700: '#5D5540', 800: '#3D382A', 900: '#24211A', 950: '#14120D',
  },
  // The reduced-price sticker. Only for markdown prices and their tags.
  sticker: {
    50: '#FFFBEA', 100: '#FFF3C2', 200: '#FFE88A', 300: '#FFDD57', 400: '#FFD23F',
    500: '#F5BE0B', 600: '#D69A05', 700: '#A87308', 800: '#87590E', 900: '#6F4911', 950: '#402604',
  },
  ink: {
    50: '#F3F6F9', 100: '#E6ECF1', 200: '#C9D4DD', 300: '#A3B2C0', 400: '#7B8C9C',
    500: '#5A6B7B', 600: '#435260', 700: '#2E3A46', 800: '#1C2530', 900: '#121A23', 950: '#0A1018',
  },
  brand: {
    50: '#E8FBF7', 100: '#C6F5EB', 200: '#8FEBD8', 300: '#52DEC2', 400: '#2AD3B4',
    500: '#14C8A8', 600: '#0FA48B', 700: '#0E8270', 800: '#0F665A', 900: '#0F534A', 950: '#04302B',
  },
  coral: {
    50: '#FFF1EF', 100: '#FFDFDB', 200: '#FFC0B8', 300: '#FF968A', 400: '#FF7A6C',
    500: '#FF6B5B', 600: '#ED4A3A', 700: '#C8382A', 800: '#A53126', 900: '#882D25', 950: '#4A130E',
  },
  amber: {
    50: '#FFF8EB', 100: '#FEEDC7', 200: '#FDDB8C', 300: '#FAC659', 400: '#F5B83D',
    500: '#EC9F14', 600: '#CC7A0C', 700: '#A3570E', 800: '#864513', 900: '#713A14', 950: '#411D06',
  },
  azure: {
    50: '#EEF6FF', 100: '#D9EBFF', 200: '#BCDCFF', 300: '#8EC6FF', 400: '#59A6FF',
    500: '#3D8BFF', 600: '#1F6CF5', 700: '#1857E1', 800: '#1A47B6', 900: '#1B3F8F', 950: '#152857',
  },
};

/** Ordered series colours for charts: distinguishable on ink-950 and in light mode. */
export const chartSeries = [
  palette.brand[400], palette.azure[400], palette.amber[400], palette.coral[400],
  palette.brand[200], palette.azure[200], palette.ink[300],
];
