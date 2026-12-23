import { useCallback, useEffect, useRef, useState } from 'react';

/** How close (px) to the bottom counts as "following" the conversation. */
const STICK_THRESHOLD = 80;

/**
 * Follow new content only while the student is already at the bottom, and only scroll the
 * message list itself (never the page). Watches sizes rather than messages, so late growth
 * (maths, images, the keyboard opening) is followed too.
 */
export function useStickToBottom() {
  const scrollRef = useRef<HTMLDivElement>(null);
  const contentRef = useRef<HTMLDivElement>(null);
  const stickRef = useRef(true);
  const lastTopRef = useRef(0);
  const [atBottom, setAtBottom] = useState(true);

  useEffect(() => {
    const scroller = scrollRef.current;
    const content = contentRef.current;
    if (!scroller || !content) return;
    const observer = new ResizeObserver(() => {
      if (stickRef.current) scroller.scrollTop = scroller.scrollHeight;
      else setAtBottom(scroller.scrollHeight - scroller.scrollTop - scroller.clientHeight < STICK_THRESHOLD);
    });
    observer.observe(scroller);
    observer.observe(content);
    return () => observer.disconnect();
  }, []);

  const onScroll = useCallback(() => {
    const el = scrollRef.current;
    if (!el) return;
    const near = el.scrollHeight - el.scrollTop - el.clientHeight < STICK_THRESHOLD;
    // Only a move up means the student left the bottom: content that grew since our own
    // scroll also reports a distance, and must not stop the following.
    if (near) stickRef.current = true;
    else if (el.scrollTop < lastTopRef.current) stickRef.current = false;
    lastTopRef.current = el.scrollTop;
    setAtBottom(near || stickRef.current);
  }, []);

  /** Jump to the latest message and follow from there. */
  const stick = useCallback(() => {
    stickRef.current = true;
    setAtBottom(true);
    const el = scrollRef.current;
    if (el) el.scrollTop = el.scrollHeight;
  }, []);

  return { scrollRef, contentRef, atBottom, onScroll, stick };
}
