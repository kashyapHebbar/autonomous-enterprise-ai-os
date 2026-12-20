import {
  useEffect,
  useId,
  useLayoutEffect,
  useMemo,
  useRef,
  useState,
  type KeyboardEvent as ReactKeyboardEvent,
  type ReactNode,
} from 'react';
import { createPortal } from 'react-dom';
import { Check, ChevronDown, Search } from 'lucide-react';

export interface DropdownOption {
  value: string;
  label: string;
  description?: string;
  badge?: string;
  badgeTone?: 'mint' | 'amber' | 'blue' | 'iris' | 'neutral';
  group?: string;
  disabled?: boolean;
}

export interface DropdownProps {
  value: string;
  onChange: (value: string) => void;
  options: DropdownOption[];
  icon?: ReactNode;
  prefix?: string;
  placeholder?: string;
  ariaLabel?: string;
  searchable?: boolean;
  searchPlaceholder?: string;
  fullWidth?: boolean;
  size?: 'sm' | 'md';
  align?: 'left' | 'right';
  disabled?: boolean;
  maxWidth?: number | string;
}

export default function Dropdown({
  value,
  onChange,
  options,
  icon,
  prefix,
  placeholder = 'Select option…',
  ariaLabel,
  searchable,
  searchPlaceholder = 'Filter options…',
  fullWidth = false,
  size = 'md',
  align = 'left',
  disabled = false,
  maxWidth,
}: DropdownProps) {
  const listboxId = useId();
  const triggerRef = useRef<HTMLButtonElement | null>(null);
  const menuRef = useRef<HTMLDivElement | null>(null);
  const searchRef = useRef<HTMLInputElement | null>(null);

  const [open, setOpen] = useState(false);
  const [query, setQuery] = useState('');
  const [activeIndex, setActiveIndex] = useState(0);
  const [coords, setCoords] = useState<{
    top: number;
    left: number;
    width: number;
    placeAbove: boolean;
  }>({ top: 0, left: 0, width: 260, placeAbove: false });

  const showSearch = searchable ?? options.length >= 6;

  const selected = useMemo(
    () => options.find((opt) => opt.value === value),
    [options, value],
  );

  const filtered = useMemo(() => {
    const q = query.trim().toLowerCase();
    if (!q) return options;
    return options.filter((opt) =>
      `${opt.label} ${opt.description ?? ''} ${opt.badge ?? ''} ${opt.group ?? ''}`
        .toLowerCase()
        .includes(q),
    );
  }, [options, query]);

  const grouped = useMemo(() => {
    const groups: Array<{ group: string | null; items: Array<{ opt: DropdownOption; flatIdx: number }> }> = [];
    filtered.forEach((opt, idx) => {
      const g = opt.group ?? null;
      const last = groups[groups.length - 1];
      if (last && last.group === g) {
        last.items.push({ opt, flatIdx: idx });
      } else {
        groups.push({ group: g, items: [{ opt, flatIdx: idx }] });
      }
    });
    return groups;
  }, [filtered]);

  function updatePosition() {
    const el = triggerRef.current;
    if (!el) return;
    const rect = el.getBoundingClientRect();
    const vw = window.innerWidth;
    const vh = window.innerHeight;
    const desiredWidth = Math.min(Math.max(rect.width, 250), Math.min(440, vw - 20));
    const spaceBelow = vh - rect.bottom;
    const spaceAbove = rect.top;
    const placeAbove = spaceBelow < 270 && spaceAbove > spaceBelow;

    let left = align === 'right' ? rect.right - desiredWidth : rect.left;
    if (left + desiredWidth > vw - 10) left = vw - desiredWidth - 10;
    if (left < 10) left = 10;

    setCoords({
      top: placeAbove ? rect.top - 6 : rect.bottom + 6,
      left,
      width: fullWidth ? Math.min(rect.width, vw - 20) : desiredWidth,
      placeAbove,
    });
  }

  useLayoutEffect(() => {
    if (!open) return;
    updatePosition();
    const idx = Math.max(
      0,
      filtered.findIndex((o) => o.value === value && !o.disabled),
    );
    setActiveIndex(idx);
    if (showSearch) {
      requestAnimationFrame(() => searchRef.current?.focus());
    }
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [open]);

  useEffect(() => {
    if (!open) return;
    function onPointerDown(e: MouseEvent) {
      const target = e.target as Node | null;
      if (!target) return;
      if (triggerRef.current?.contains(target) || menuRef.current?.contains(target)) return;
      setOpen(false);
    }
    function onReposition() {
      updatePosition();
    }
    function onEscape(e: KeyboardEvent) {
      if (e.key === 'Escape') {
        setOpen(false);
        triggerRef.current?.focus();
      }
    }
    document.addEventListener('mousedown', onPointerDown);
    window.addEventListener('resize', onReposition);
    window.addEventListener('scroll', onReposition, true);
    document.addEventListener('keydown', onEscape);
    return () => {
      document.removeEventListener('mousedown', onPointerDown);
      window.removeEventListener('resize', onReposition);
      window.removeEventListener('scroll', onReposition, true);
      document.removeEventListener('keydown', onEscape);
    };
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [open, align, fullWidth]);

  function commitSelection(opt: DropdownOption) {
    if (opt.disabled) return;
    onChange(opt.value);
    setOpen(false);
    setQuery('');
    triggerRef.current?.focus();
  }

  function handleKeyDown(e: ReactKeyboardEvent) {
    if (disabled) return;
    if (!open) {
      if (e.key === 'ArrowDown' || e.key === 'ArrowUp' || e.key === 'Enter' || e.key === ' ') {
        e.preventDefault();
        setOpen(true);
      }
      return;
    }
    if (e.key === 'ArrowDown') {
      e.preventDefault();
      if (!filtered.length) return;
      setActiveIndex((prev) => (prev + 1) % filtered.length);
    } else if (e.key === 'ArrowUp') {
      e.preventDefault();
      if (!filtered.length) return;
      setActiveIndex((prev) => (prev - 1 + filtered.length) % filtered.length);
    } else if (e.key === 'Enter') {
      const candidate = filtered[activeIndex];
      if (candidate && !candidate.disabled) {
        e.preventDefault();
        commitSelection(candidate);
      }
    }
  }

  return (
    <>
      <button
        ref={triggerRef}
        type="button"
        disabled={disabled}
        aria-label={ariaLabel || prefix || placeholder}
        aria-haspopup="listbox"
        aria-expanded={open}
        aria-controls={open ? listboxId : undefined}
        onKeyDown={handleKeyDown}
        onClick={() => {
          if (disabled) return;
          setOpen((prev) => !prev);
          if (open) setQuery('');
        }}
        className={`sota-dd-trigger ${size === 'sm' ? 'is-sm' : ''} ${fullWidth ? 'is-full' : ''} ${open ? 'is-open' : ''}`}
        style={maxWidth ? { maxWidth } : undefined}
      >
        {icon && <span className="sota-dd-icon">{icon}</span>}
        {prefix && <span className="sota-dd-prefix">{prefix}</span>}
        <span className={`sota-dd-label ${!selected ? 'is-placeholder' : ''}`}>
          {selected ? selected.label : placeholder}
        </span>
        {selected?.badge && (
          <span className={`sota-dd-badge ${selected.badgeTone || 'neutral'}`}>
            {selected.badge}
          </span>
        )}
        <ChevronDown size={15} className={`sota-dd-chevron ${open ? 'is-open' : ''}`} />
      </button>

      {open &&
        createPortal(
          <div
            ref={menuRef}
            id={listboxId}
            role="listbox"
            aria-label={ariaLabel || prefix || placeholder}
            className={`sota-dd-menu ${coords.placeAbove ? 'is-above' : ''}`}
            style={{
              top: coords.top,
              left: coords.left,
              width: coords.width,
            }}
            onKeyDown={handleKeyDown}
          >
            {showSearch && (
              <div className="sota-dd-search">
                <Search size={14} />
                <input
                  ref={searchRef}
                  type="text"
                  value={query}
                  placeholder={searchPlaceholder}
                  aria-label={searchPlaceholder}
                  onChange={(e) => {
                    setQuery(e.target.value);
                    setActiveIndex(0);
                  }}
                />
              </div>
            )}

            <div className="sota-dd-list">
              {grouped.length === 0 ? (
                <div className="sota-dd-empty">No matching options</div>
              ) : (
                grouped.map((section, sIdx) => (
                  <div key={`${section.group ?? 'default'}-${sIdx}`} className="sota-dd-group">
                    {section.group && <div className="sota-dd-group-title">{section.group}</div>}
                    {section.items.map(({ opt, flatIdx }) => {
                      const isSelected = opt.value === value;
                      const isActive = flatIdx === activeIndex;
                      return (
                        <button
                          key={opt.value}
                          type="button"
                          role="option"
                          aria-selected={isSelected}
                          disabled={opt.disabled}
                          onMouseEnter={() => setActiveIndex(flatIdx)}
                          onClick={() => commitSelection(opt)}
                          className={`sota-dd-option ${isSelected ? 'is-selected' : ''} ${isActive ? 'is-active' : ''}`}
                        >
                          <div className="sota-dd-option-copy">
                            <div className="sota-dd-option-top">
                              <span className="sota-dd-option-label">{opt.label}</span>
                              {opt.badge && (
                                <span className={`sota-dd-badge ${opt.badgeTone || 'neutral'}`}>
                                  {opt.badge}
                                </span>
                              )}
                            </div>
                            {opt.description && (
                              <span className="sota-dd-option-desc">{opt.description}</span>
                            )}
                          </div>
                          <span className="sota-dd-check">
                            {isSelected ? <Check size={14} /> : null}
                          </span>
                        </button>
                      );
                    })}
                  </div>
                ))
              )}
            </div>
          </div>,
          document.body,
        )}
    </>
  );
}
