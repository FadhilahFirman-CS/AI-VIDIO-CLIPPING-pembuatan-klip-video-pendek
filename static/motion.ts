declare global {
  interface Window { gsap?: { fromTo: (targets: Element | Element[], from: Record<string, unknown>, to: Record<string, unknown>) => unknown; to: (target: Element, vars: Record<string, unknown>) => unknown; }; }
}

type MotionWindow = Window & { gsap?: Window['gsap'] };
const motionWindow = window as MotionWindow;
const reducedMotion = window.matchMedia('(prefers-reduced-motion: reduce)').matches;

function animateIn(targets: Element | Element[], vars: Record<string, unknown>): void {
  if (!motionWindow.gsap || reducedMotion) return;
  motionWindow.gsap.fromTo(targets, { autoAlpha: 0, y: 18, filter: 'blur(5px)' }, {
    autoAlpha: 1, y: 0, filter: 'blur(0px)', duration: 0.72, stagger: 0.09,
    ease: 'power3.out', clearProps: 'filter', ...vars,
  });
}

document.addEventListener('DOMContentLoaded', () => {
  const panels = [...document.querySelectorAll<HTMLElement>('.panel')];
  animateIn(panels, { y: 24, duration: 0.9, stagger: 0.16 });
  animateIn([...document.querySelectorAll<HTMLElement>('.hero > *')], { y: 20, stagger: 0.11, duration: 0.8 });

  const advanced = document.querySelector<HTMLDetailsElement>('#advancedSettings');
  const cards = [...document.querySelectorAll<HTMLElement>('.advanced-content > *')];
  advanced?.addEventListener('toggle', () => {
    if (!advanced.open || !motionWindow.gsap || reducedMotion) return;
    motionWindow.gsap.fromTo(cards, { autoAlpha: 0, y: 18, scale: 0.985 }, {
      autoAlpha: 1, y: 0, scale: 1, duration: 0.52, stagger: 0.085, ease: 'back.out(1.25)', clearProps: 'all',
    });
  });

  document.querySelectorAll<HTMLSelectElement>('.visual-select').forEach((select) => {
    select.addEventListener('change', () => {
      if (!motionWindow.gsap || reducedMotion) return;
      motionWindow.gsap.to(select, { scale: 1.025, duration: 0.12, yoyo: true, repeat: 1, ease: 'power2.out' });
    });
  });

  document.querySelectorAll<HTMLElement>('.tab, .primary, .download-all').forEach((button) => {
    button.addEventListener('pointerenter', () => {
      if (motionWindow.gsap && !reducedMotion) motionWindow.gsap.to(button, { y: -2, duration: 0.2, ease: 'power2.out' });
    });
    button.addEventListener('pointerleave', () => {
      if (motionWindow.gsap && !reducedMotion) motionWindow.gsap.to(button, { y: 0, duration: 0.25, ease: 'power2.out' });
    });
  });
});

export {};
