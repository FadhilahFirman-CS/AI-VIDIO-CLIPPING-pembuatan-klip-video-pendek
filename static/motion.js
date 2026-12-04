"use strict";
(() => {
  const reduced = window.matchMedia("(prefers-reduced-motion: reduce)").matches;
  const gsapApi = window.gsap;
  const animateIn = (targets, vars = {}) => {
    if (!gsapApi || reduced || !targets.length) return;
    gsapApi.fromTo(targets, { autoAlpha: 0, y: 18, filter: "blur(5px)" }, {
      autoAlpha: 1, y: 0, filter: "blur(0px)", duration: .72, stagger: .09,
      ease: "power3.out", clearProps: "filter", ...vars
    });
  };
  document.addEventListener("DOMContentLoaded", () => {
    animateIn([...document.querySelectorAll(".panel")], { y: 24, duration: .9, stagger: .16 });
    animateIn([...document.querySelectorAll(".hero > *")], { y: 20, stagger: .11, duration: .8 });
    const advanced = document.querySelector("#advancedSettings");
    const cards = [...document.querySelectorAll(".advanced-content > *")];
    advanced?.addEventListener("toggle", () => {
      if (!advanced.open || !gsapApi || reduced) return;
      gsapApi.fromTo(cards, { autoAlpha: 0, y: 18, scale: .985 }, {
        autoAlpha: 1, y: 0, scale: 1, duration: .52, stagger: .085,
        ease: "back.out(1.25)", clearProps: "all"
      });
    });
    document.querySelectorAll(".visual-select").forEach((select) => {
      select.addEventListener("change", () => {
        if (gsapApi && !reduced) gsapApi.to(select, { scale: 1.025, duration: .12, yoyo: true, repeat: 1, ease: "power2.out" });
      });
    });
    document.querySelectorAll(".tab, .primary, .download-all").forEach((button) => {
      button.addEventListener("pointerenter", () => { if (gsapApi && !reduced) gsapApi.to(button, { y: -2, duration: .2, ease: "power2.out" }); });
      button.addEventListener("pointerleave", () => { if (gsapApi && !reduced) gsapApi.to(button, { y: 0, duration: .25, ease: "power2.out" }); });
    });
  });
})();
