import { useEffect, useRef, useState } from 'react';
import { type Command, keyLabel, menuItems, MENUS, useCommandVersion } from '../commands';
import { Icon } from './Icon';
import { menuKeys } from './Overlays';

export function MenuBar() {
  useCommandVersion();
  const [open, setOpen] = useState<number | null>(null);
  const element = useRef<HTMLDivElement>(null);
  const resolved = MENUS.map((menu) => ({ title: menu.title, items: menuItems(menu.items) }));
  const close = (refocus: boolean) => {
    if (refocus && open !== null) element.current?.querySelectorAll<HTMLElement>('.menu-title')[open]?.focus();
    setOpen(null);
  };
  useEffect(() => {
    if (open === null) return;
    const outside = (event: MouseEvent) => !element.current?.contains(event.target as Node) && setOpen(null);
    const onBlur = () => setOpen(null);
    const onKey = (event: KeyboardEvent) => {
      if (event.key !== 'Escape') return;
      element.current?.querySelectorAll<HTMLElement>('.menu-title')[open]?.focus();
      setOpen(null);
    };
    window.addEventListener('mousedown', outside);
    window.addEventListener('blur', onBlur);
    window.addEventListener('keydown', onKey);
    return () => {
      window.removeEventListener('mousedown', outside);
      window.removeEventListener('blur', onBlur);
      window.removeEventListener('keydown', onKey);
    };
  }, [open]);
  return (
    <nav className="menubar" ref={element} role="menubar" aria-label="主菜单">
      {resolved.map((menu, index) => {
        const disabled = menu.items.length === 0;
        return (
          <div
            key={menu.title}
            className="menu-group"
            onKeyDown={(event) => {
              if (event.key !== 'ArrowRight' && event.key !== 'ArrowLeft') return;
              const step = event.key === 'ArrowRight' ? 1 : -1;
              let next = index;
              for (let i = 0; i < resolved.length; i += 1) {
                next = (next + step + resolved.length) % resolved.length;
                if (resolved[next].items.length > 0) break;
              }
              element.current?.querySelectorAll<HTMLElement>('.menu-title')[next]?.focus();
              if (open !== null) setOpen(resolved[next].items.length > 0 ? next : null);
              event.preventDefault();
            }}
          >
            <button
              type="button"
              className="menu-title"
              role="menuitem"
              disabled={disabled}
              aria-haspopup="menu"
              aria-expanded={!disabled && open === index}
              onClick={() => !disabled && setOpen(open === index ? null : index)}
              onMouseEnter={() => !disabled && open !== null && setOpen(index)}
              onKeyDown={(event) => !disabled && event.key === 'ArrowDown' && (setOpen(index), event.preventDefault())}
            >
              {menu.title}
            </button>
            {!disabled && open === index && <Drop items={menu.items} onClose={close} />}
          </div>
        );
      })}
    </nav>
  );
}

function Drop({ items, onClose }: { items: (Command | null)[]; onClose: (refocus: boolean) => void }) {
  const element = useRef<HTMLDivElement>(null);
  useEffect(() => element.current?.querySelector<HTMLElement>('button:enabled')?.focus(), []);
  return (
    <div className="drop" role="menu" ref={element} onKeyDown={(event) => menuKeys(event, () => onClose(true))}>
      {items.map((command, index) =>
        command ? (
          <button
            type="button"
            role={command.checked === undefined ? 'menuitem' : 'menuitemcheckbox'}
            aria-checked={command.checked}
            key={command.id}
            disabled={command.enabled === false}
            onClick={() => {
              onClose(false);
              command.run();
            }}
          >
            <span className="menu-check">{command.checked && <Icon name="check" size={12} />}</span>
            <span className="grow">{command.title}</span>
            {command.keys?.[0] && <kbd>{keyLabel(command.keys[0])}</kbd>}
          </button>
        ) : (
          <hr key={index} />
        ),
      )}
    </div>
  );
}
