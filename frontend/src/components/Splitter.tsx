import { type PointerEvent, useState } from 'react';

const MIN = 220;
const MAX = 620;
const clamp = (value: number) => Math.min(MAX, Math.max(MIN, value));

export function useWidth(key: string, initial: number): [number, (width: number) => void] {
  const [width, setWidth] = useState(() => clamp(Number(localStorage.getItem(key)) || initial));
  return [
    width,
    (next) => {
      setWidth(clamp(next));
      try {
        localStorage.setItem(key, String(clamp(next)));
      } catch {
        // Ignore storage quota errors.
      }
    },
  ];
}

interface Props {
  label: string;
  width: number;
  /** 1 when dragging right makes the panel wider, -1 when it makes it narrower. */
  direction: 1 | -1;
  onChange: (width: number) => void;
}

export function Splitter({ label, width, direction, onChange }: Props) {
  const start = (event: PointerEvent<HTMLDivElement>) => {
    if (event.button !== 0) return;
    const origin = event.clientX;
    const handle = event.currentTarget;
    handle.setPointerCapture(event.pointerId);
    const drag = (moved: globalThis.PointerEvent) => onChange(width + (moved.clientX - origin) * direction);
    handle.addEventListener('pointermove', drag);
    handle.addEventListener('lostpointercapture', () => handle.removeEventListener('pointermove', drag), {
      once: true,
    });
  };
  return (
    <div
      className="splitter"
      role="separator"
      aria-orientation="vertical"
      aria-label={label}
      aria-valuenow={width}
      aria-valuemin={MIN}
      aria-valuemax={MAX}
      tabIndex={0}
      onPointerDown={start}
      onKeyDown={(event) => {
        if (event.key === 'ArrowLeft') onChange(width - 16 * direction);
        if (event.key === 'ArrowRight') onChange(width + 16 * direction);
      }}
    />
  );
}
