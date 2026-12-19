import * as Dialog from '@radix-ui/react-dialog';
import { X } from 'lucide-react';
import { useRef, type ReactNode } from 'react';

export default function Drawer({
  title,
  subtitle,
  onClose,
  children,
  footer,
  wide = false,
}: {
  title: string;
  subtitle?: string;
  onClose: () => void;
  children: ReactNode;
  footer?: ReactNode;
  wide?: boolean;
}) {
  const trigger = useRef(document.activeElement);
  return (
    <Dialog.Root
      open
      onOpenChange={(open) => {
        if (!open) onClose();
      }}
    >
      <Dialog.Portal>
        <Dialog.Overlay className="sota-drawer-overlay">
          <Dialog.Content
            onCloseAutoFocus={(event) => {
              if (trigger.current instanceof HTMLElement && trigger.current.isConnected) {
                event.preventDefault();
                trigger.current.focus();
              }
            }}
            className={`sota-drawer ${wide ? 'sota-drawer-wide' : ''}`}
            aria-describedby={undefined}
          >
            <header className="sota-drawer-head">
              <div>
                <Dialog.Title className="sota-drawer-title">{title}</Dialog.Title>
                {subtitle && <p className="sota-drawer-sub">{subtitle}</p>}
              </div>
              <button
                type="button"
                className="icon-button"
                aria-label="Close panel"
                onClick={onClose}
              >
                <X size={18} />
              </button>
            </header>
            <div className="sota-drawer-body">{children}</div>
            {footer && <footer className="sota-drawer-foot">{footer}</footer>}
          </Dialog.Content>
        </Dialog.Overlay>
      </Dialog.Portal>
    </Dialog.Root>
  );
}
