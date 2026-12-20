/**
 * Keep a workspace's active tab in the URL (`?tab=<tab>`), as the legacy
 * Campaign tabs keep theirs in the path. Refreshing the page or following a
 * report's Back link then restores the tab the admin was working in.
 */

import { useSearchParams } from 'react-router-dom';

export function useUrlTab<T extends string>(
  validTabs: readonly T[],
  defaultTab: T,
): [T, (tab: T) => void] {
  const [searchParams, setSearchParams] = useSearchParams();
  const requested = searchParams.get('tab');
  const tab = requested !== null && (validTabs as readonly string[]).includes(requested) ? (requested as T) : defaultTab;

  const setTab = (next: T): void => {
    if (next === tab) return;
    setSearchParams(
      (previous) => {
        const params = new URLSearchParams(previous);
        if (next === defaultTab) {
          params.delete('tab');
        } else {
          params.set('tab', next);
        }
        return params;
      },
      { replace: true },
    );
  };

  return [tab, setTab];
}
