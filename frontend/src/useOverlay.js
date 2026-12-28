import { useEffect, useRef } from 'react';

// For bottom sheets and full-screen viewers on phones:
// - the phone's Back button (or Escape) closes the overlay instead of leaving the page
// - the page behind it can't scroll, even on iOS
// `canClose` lets the caller refuse (e.g. while a booking is being saved).
export function useOverlay(open, onClose, canClose = () => true) {
  const closeRef = useRef(onClose);
  const canRef = useRef(canClose);
  closeRef.current = onClose;
  canRef.current = canClose;

  useEffect(() => {
    if (!open) return undefined;

    // Scroll lock: pin the body where it is (overflow:hidden alone doesn't hold on iOS).
    const y = window.scrollY;
    const body = document.body.style;
    const saved = { position: body.position, top: body.top, left: body.left, right: body.right, overflow: body.overflow };
    Object.assign(body, { position: 'fixed', top: `-${y}px`, left: '0', right: '0', overflow: 'hidden' });

    // Back button: add a history entry that Back pops.
    let poppedByBack = false;
    window.history.pushState({ overlay: true }, '');
    const onPop = () => {
      if (!canRef.current()) { window.history.pushState({ overlay: true }, ''); return; }
      poppedByBack = true;
      closeRef.current();
    };
    const onKey = (e) => { if (e.key === 'Escape' && canRef.current()) closeRef.current(); };
    window.addEventListener('popstate', onPop);
    window.addEventListener('keydown', onKey);

    return () => {
      window.removeEventListener('popstate', onPop);
      window.removeEventListener('keydown', onKey);
      Object.assign(body, saved);
      window.scrollTo(0, y);
      // Closed some other way (tap outside, Cancel, booked): drop our history entry.
      if (!poppedByBack && window.history.state && window.history.state.overlay) window.history.back();
    };
  }, [open]);
}
