import { useEffect, useState } from "react";

export function usePersistentState(key, initial) {
  const storageKey = `nbaprops.${key}`;
  const [value, setValue] = useState(() => {
    try {
      const saved = localStorage.getItem(storageKey);
      return saved == null ? initial : JSON.parse(saved);
    } catch {
      return initial;
    }
  });
  useEffect(() => {
    try {
      localStorage.setItem(storageKey, JSON.stringify(value));
    } catch {
    }
  }, [storageKey, value]);
  return [value, setValue];
}
