import { useEffect } from 'react';

/** Tab title of a page named after something loaded from the server; static pages use `metadata`. */
export function usePageTitle(name?: string) {
  useEffect(() => {
    if (!name) return;
    const before = document.title;
    const title = `${name} | Vbook LM`;
    document.title = title;
    // The next page may have set its own title already.
    return () => { if (document.title === title) document.title = before; };
  }, [name]);
}
