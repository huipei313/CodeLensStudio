import { type ReactNode, useEffect, useRef } from 'react';
import { Icon } from './Icon';

interface Props {
  title: string;
  onClose: () => void;
  narrow?: boolean;
  wide?: boolean;
  children: ReactNode;
}

export function Dialog({ title, onClose, narrow, wide, children }: Props) {
  const element = useRef<HTMLDialogElement>(null);
  useEffect(() => {
    const dialog = element.current;
    if (dialog && !dialog.open) dialog.showModal();
  }, []);
  return (
    <dialog
      ref={element}
      className={`dialog${narrow ? ' narrow' : ''}${wide ? ' wide' : ''}`}
      aria-label={title}
      onClose={onClose}
      onMouseDown={(event) => event.target === element.current && element.current.close()}
    >
      <div className="dialog-body">
        <header className="dialog-head">
          <h2>{title}</h2>
          <button type="button" className="icon-button" onClick={() => element.current?.close()} title="关闭">
            <Icon name="close" />
          </button>
        </header>
        {children}
      </div>
    </dialog>
  );
}
