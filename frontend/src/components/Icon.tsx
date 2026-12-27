const PATHS = {
  back: 'M10 3 5 8l5 5',
  forward: 'm6 3 5 5-5 5',
  up: 'm3 10 5-5 5 5',
  down: 'm3 6 5 5 5-5',
  close: 'm4 4 8 8m0-8-8 8',
  folder: 'M2 4.5h4l1.5 1.5H14v7H2z',
  file: 'M4 2h5l3 3v9H4zM9 2v3h3',
  search: 'M7 11.5a4.5 4.5 0 1 0 0-9 4.5 4.5 0 0 0 0 9ZM10.5 10.5 14 14',
  warning: 'M8 2.5 14.5 13.5h-13zM8 6.5v3.2M8 11.6v.4',
  refresh: 'M13 8a5 5 0 1 1-1.6-3.7M13 2v3h-3',
  filter: 'M2 3h12L9.5 8.5V13l-3-1.5v-3z',
  trash: 'M3 4.5h10M6 4.5V3h4v1.5M4.5 4.5 5 13.5h6l.5-9',
  plus: 'M8 3v10M3 8h10',
  minus: 'M3 8h10',
  edit: 'm3 13 .6-2.8L10.5 3.3l2.2 2.2-6.9 6.9z',
  slice: 'M3 3.5h6M3 8h4M3 12.5h6M9 3.5h1.5a2.2 2.2 0 0 1 0 4.5H7',
  check: 'm3.5 8.5 3 3 6-7',
  note: 'M3 2.5h10v8L10 13.5H3zM10 13.5v-3h3M5.5 5.5h5M5.5 8h3',
  shield: 'M8 2 13 4v4c0 3-2.2 5-5 6-2.8-1-5-3-5-6V4zM8 5.5v3M8 10.6v.2',
  files: 'M5.5 2.5h5l2.5 2.5v6.5h-7.5zM5.5 4.5H3v9h7.5v-2',
  settings:
    'M8 10.2a2.2 2.2 0 1 0 0-4.4 2.2 2.2 0 0 0 0 4.4ZM8 1.8v2M8 12.2v2M1.8 8h2M12.2 8h2M3.6 3.6 5 5M11 11l1.4 1.4M3.6 12.4 5 11M11 5l1.4-1.4',
  sidebar: 'M2 3h12v10H2zM6 3v10',
  inspector: 'M2 3h12v10H2zM10 3v10',
  repo: 'M4 2.5h8.5v11H5.2A1.7 1.7 0 0 1 3.5 12V4A1.5 1.5 0 0 1 5 2.5M3.6 11.6h8.9',
} as const;

export type IconName = keyof typeof PATHS;

export function Icon({ name, size = 16 }: { name: IconName; size?: number }) {
  return (
    <svg className="icon" width={size} height={size} viewBox="0 0 16 16" aria-hidden="true">
      <path d={PATHS[name]} />
    </svg>
  );
}
