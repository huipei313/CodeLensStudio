import { type MouseEvent, type ReactNode, useEffect, useLayoutEffect, useRef, useSyncExternalStore } from 'react';
import { Dialog } from './Dialog';
import { Icon } from './Icon';

/** Messages, confirmations and context menus that any part of the application can raise. */

interface Toast {
  id: number;
  text: string;
  tone: 'info' | 'error';
}

interface Confirmation {
  title: string;
  message: string;
  action: string;
  danger?: boolean;
}

export interface MenuItem {
  label: string;
  run: () => void;
  disabled?: boolean;
}

interface State {
  toasts: Toast[];
  confirmation: (Confirmation & { answer: (yes: boolean) => void }) | null;
  menu: { x: number; y: number; items: (MenuItem | null)[] } | null;
}

let state: State = { toasts: [], confirmation: null, menu: null };
const listeners = new Set<() => void>();
const update = (patch: Partial<State>) => {
  state = { ...state, ...patch };
  for (const listener of listeners) listener();
};
const subscribe = (listener: () => void) => {
  listeners.add(listener);
  return () => void listeners.delete(listener);
};

let sequence = 0;
const dismiss = (id: number) => update({ toasts: state.toasts.filter((toast) => toast.id !== id) });

export function toast(text: string, tone: Toast['tone'] = 'info') {
  const id = ++sequence;
  // The same failure can be reported by several requests at once.
  update({ toasts: [...state.toasts.filter((item) => item.text !== text), { id, text, tone }].slice(-4) });
  setTimeout(() => dismiss(id), tone === 'error' ? 12_000 : 3500);
}

export const confirmAction = (confirmation: Confirmation) =>
  new Promise<boolean>((resolve) => {
    state.confirmation?.answer(false);
    update({
      confirmation: {
        ...confirmation,
        answer: (yes) => {
          update({ confirmation: null });
          resolve(yes);
        },
      },
    });
  });

export function contextMenu(event: MouseEvent, items: (MenuItem | null)[]) {
  event.preventDefault();
  update({ menu: { x: event.clientX, y: event.clientY, items } });
}

export async function copyText(text: string, done: string) {
  try {
    await navigator.clipboard.writeText(text);
    toast(done);
  } catch {
    toast('浏览器没有允许访问剪贴板。', 'error');
  }
}

export function Overlays(): ReactNode {
  const { toasts, confirmation, menu } = useSyncExternalStore(subscribe, () => state);
  const toastBox = useRef<HTMLDivElement>(null);
  useEffect(
    () => () => {
      state.confirmation?.answer(false);
      state = { toasts: [], confirmation: null, menu: null };
    },
    [],
  );
  useLayoutEffect(() => {
    const box = toastBox.current as (HTMLDivElement & { showPopover?: () => void; hidePopover?: () => void }) | null;
    if (!box?.showPopover || !box.hidePopover) return;
    if (toasts.length > 0) {
      try {
        box.hidePopover();
      } catch {
        // Not currently open.
      }
      try {
        box.showPopover();
      } catch {
        // Unsupported or detached.
      }
    } else {
      try {
        box.hidePopover();
      } catch {
        // Already closed.
      }
    }
  }, [toasts]);
  return (
    <>
      {confirmation && (
        <Dialog title={confirmation.title} onClose={() => confirmation.answer(false)} narrow>
          <p className="wrap">{confirmation.message}</p>
          <footer className="dialog-foot">
            <span className="grow" />
            <button type="button" className="button" autoFocus onClick={() => confirmation.answer(false)}>
              取消
            </button>
            <button
              type="button"
              className={`button ${confirmation.danger ? 'danger' : 'primary'}`}
              onClick={() => confirmation.answer(true)}
            >
              {confirmation.action}
            </button>
          </footer>
        </Dialog>
      )}
      {menu && <Menu key={`${menu.x}-${menu.y}`} {...menu} />}
      <div className="toasts" popover="manual" aria-live="polite" ref={toastBox}>
        {toasts.map((item) => (
          <div key={item.id} className={`toast ${item.tone}`} role={item.tone === 'error' ? 'alert' : 'status'}>
            <span className="grow wrap">{item.text}</span>
            <button type="button" className="icon-button" title="关闭提示" aria-label="关闭提示" onClick={() => dismiss(item.id)}>
              <Icon name="close" size={14} />
            </button>
          </div>
        ))}
      </div>
    </>
  );
}

function Menu({ x, y, items }: NonNullable<State['menu']>) {
  const element = useRef<HTMLDivElement>(null);
  const close = () => update({ menu: null });
  useLayoutEffect(() => {
    const box = element.current!;
    box.style.left = `${Math.max(4, Math.min(x, window.innerWidth - box.offsetWidth - 4))}px`;
    box.style.top = `${Math.max(4, Math.min(y, window.innerHeight - box.offsetHeight - 4))}px`;
    box.querySelector('button')?.focus();
  }, [x, y]);
  useEffect(() => {
    const outside = (event: Event) => !element.current?.contains(event.target as Node) && close();
    window.addEventListener('mousedown', outside);
    window.addEventListener('blur', close);
    window.addEventListener('resize', close);
    return () => {
      window.removeEventListener('mousedown', outside);
      window.removeEventListener('blur', close);
      window.removeEventListener('resize', close);
    };
  }, []);
  return (
    <div className="drop context-menu" role="menu" ref={element} onKeyDown={(event) => menuKeys(event, close)}>
      {items.map((item, index) =>
        item ? (
          <button
            type="button"
            role="menuitem"
            key={item.label}
            disabled={item.disabled}
            onClick={() => {
              close();
              item.run();
            }}
          >
            {item.label}
          </button>
        ) : (
          <hr key={index} />
        ),
      )}
    </div>
  );
}

/** Arrow keys, Home, End and Escape inside an open menu. */
export function menuKeys(event: React.KeyboardEvent<HTMLElement>, close: () => void) {
  const buttons = [...event.currentTarget.querySelectorAll<HTMLButtonElement>('button:enabled')];
  if (buttons.length === 0 && event.key !== 'Escape') return;
  const at = buttons.indexOf(document.activeElement as HTMLButtonElement);
  const move = {
    ArrowDown: at < 0 ? 0 : at + 1,
    ArrowUp: at < 0 ? -1 : at - 1,
    Home: 0,
    End: -1,
  }[event.key];
  if (event.key === 'Escape') close();
  else if (move !== undefined) buttons.at(move % buttons.length)?.focus();
  else return;
  event.preventDefault();
  event.stopPropagation();
}
