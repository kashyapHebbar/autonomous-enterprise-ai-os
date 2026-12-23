import { useSyncExternalStore } from 'react';
import { useUiPrefs } from '../lib/uiPreferences';

const reduced = window.matchMedia('(prefers-reduced-motion: reduce)');
function subscribe(update: () => void) {
  reduced.addEventListener('change', update);
  return () => reduced.removeEventListener('change', update);
}
export function useMotion() {
  const prefs = useUiPrefs();
  const systemReduced = useSyncExternalStore(subscribe, () => reduced.matches);
  return prefs.motion && !systemReduced;
}
