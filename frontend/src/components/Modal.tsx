import * as Dialog from '@radix-ui/react-dialog';
import { useRef, type ReactNode } from 'react';

export default function Modal({
  title,
  className,
  onClose,
  children,
}: {
  title: string;
  className: string;
  onClose: () => void;
  children: ReactNode;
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
        <Dialog.Overlay className={'ux-modal-overlay ' + className + '-backdrop'}>
          <Dialog.Content
            onCloseAutoFocus={(event) => {
              if (trigger.current instanceof HTMLElement && trigger.current.isConnected) {
                event.preventDefault();
                trigger.current.focus();
              }
            }}
            className={className}
            aria-describedby={undefined}
          >
            <Dialog.Title className="visually-hidden">{title}</Dialog.Title>
            {children}
          </Dialog.Content>
        </Dialog.Overlay>
      </Dialog.Portal>
    </Dialog.Root>
  );
}
