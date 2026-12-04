import { Activity, ClipboardCheck, Package } from 'lucide-react';

/**
 * The app follows a manager's evening: decide on tonight's expiring stock,
 * check the batches and movements behind it, then the evidence. Every page
 * reads recorded data.
 */
export const NAV_SECTIONS = [
  {
    title: 'Tonight',
    items: [
      { path: '/decisions', icon: ClipboardCheck, label: 'Markdown queue', hint: 'Expiring stock to decide on', tone: 'brand', data: 'live' },
    ],
  },
  {
    title: 'Stock',
    items: [
      { path: '/stock', icon: Package, label: 'Stock', hint: 'Batches and every movement', tone: 'brand', data: 'live' },
    ],
  },
  {
    title: 'Evidence',
    items: [
      { path: '/benchmarks', icon: Activity, label: 'Evidence', hint: 'How the pricing is tested', tone: 'brand', data: 'live' },
    ],
  },
];

export const NAV_ITEMS = NAV_SECTIONS.flatMap((section) => section.items);

export const MOBILE_NAV = NAV_ITEMS;

export function navItemFor(pathname) {
  return NAV_ITEMS.find((item) => pathname === item.path || pathname.startsWith(`${item.path}/`));
}
