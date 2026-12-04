"use strict";
(() => {
  const closeAll = (except) => document.querySelectorAll(".select-control.is-open").forEach((control) => {
    if (control !== except) close(control);
  });
  const close = (control) => {
    control.classList.remove("is-open");
    control.querySelector(".select-trigger")?.setAttribute("aria-expanded", "false");
    control.querySelector(".select-menu")?.setAttribute("hidden", "");
  };
  const enhance = (select) => {
    if (select.dataset.customized) return;
    select.dataset.customized = "true";
    const label = select.closest(".select-field");
    const control = document.createElement("span");
    control.className = "select-control";
    select.parentNode.insertBefore(control, select);
    control.append(select);
    select.classList.add("native-select");

    const trigger = document.createElement("button");
    trigger.className = "select-trigger";
    trigger.type = "button";
    trigger.setAttribute("aria-haspopup", "listbox");
    trigger.setAttribute("aria-expanded", "false");
    if (label) trigger.setAttribute("aria-label", label.childNodes[0].textContent.trim());
    const value = document.createElement("span");
    value.className = "select-value";
    const caret = document.createElement("span");
    caret.className = "select-caret";
    caret.setAttribute("aria-hidden", "true");
    trigger.append(value, caret);

    const menu = document.createElement("span");
    menu.className = "select-menu";
    menu.setAttribute("role", "listbox");
    menu.hidden = true;
    const options = [...select.options];
    const buttons = options.map((option, index) => {
      const item = document.createElement("button");
      item.className = "select-option";
      item.type = "button";
      item.setAttribute("role", "option");
      item.dataset.index = String(index);
      item.textContent = option.textContent.trim();
      item.addEventListener("click", () => {
        select.selectedIndex = index;
        select.dispatchEvent(new Event("change", { bubbles: true }));
        sync();
        close(control);
        trigger.focus();
      });
      menu.append(item);
      return item;
    });
    control.append(trigger, menu);

    const sync = () => {
      const selected = select.selectedIndex;
      value.textContent = options[selected]?.textContent.trim() || "Pilih opsi";
      buttons.forEach((item, index) => {
        const active = index === selected;
        item.classList.toggle("is-selected", active);
        item.setAttribute("aria-selected", String(active));
      });
    };
    trigger.addEventListener("click", () => {
      const opening = !control.classList.contains("is-open");
      closeAll(control);
      control.classList.toggle("is-open", opening);
      trigger.setAttribute("aria-expanded", String(opening));
      menu.hidden = !opening;
      if (opening) buttons[select.selectedIndex]?.scrollIntoView({ block: "nearest" });
    });
    trigger.addEventListener("keydown", (event) => {
      if (!["ArrowDown", "ArrowUp", "Enter", " "].includes(event.key)) return;
      event.preventDefault();
      if (!control.classList.contains("is-open")) trigger.click();
      const offset = event.key === "ArrowUp" ? -1 : 1;
      const next = Math.max(0, Math.min(buttons.length - 1, select.selectedIndex + offset));
      buttons[next]?.focus();
    });
    menu.addEventListener("keydown", (event) => {
      const current = Number(document.activeElement?.dataset.index || 0);
      let next = current;
      if (event.key === "ArrowDown") next = Math.min(buttons.length - 1, current + 1);
      else if (event.key === "ArrowUp") next = Math.max(0, current - 1);
      else if (event.key === "Escape") { close(control); trigger.focus(); return; }
      else if (event.key === "Home") next = 0;
      else if (event.key === "End") next = buttons.length - 1;
      else return;
      event.preventDefault();
      buttons[next]?.focus();
    });
    select.addEventListener("change", sync);
    sync();
  };

  document.addEventListener("DOMContentLoaded", () => {
    document.querySelectorAll("select.visual-select").forEach(enhance);
    document.addEventListener("click", (event) => {
      if (!event.target.closest(".select-control")) closeAll(null);
    });
  });
})();
