(() => {
'use strict';
const sidebarBindings = new WeakMap();
const sidebarCurrentItem = '.sidebar-item:is(.active, [aria-current="page"])';
let nextSidebarId = 0;

function bindSidebar(sidebar, {
  narrowQuery = '(width < 900px)', expandLabel = '展开导航', collapseLabel = '收起导航',
  mode = 'side', moreLabel = '更多导航', tooltips
} = {}) {
  if (sidebarBindings.has(sidebar)) return sidebarBindings.get(sidebar);
  const app = sidebar.parentElement;
  const toggle = sidebar.querySelector('.sidebar-toggle');
  if (!app?.matches('.app-container') || !toggle) {
    throw new Error('bindSidebar requires a sidebar inside .app-container with a .sidebar-toggle button.');
  }
  const primary = sidebar.querySelector('.sidebar-primary');
  function validateMode(value) {
    if (value !== 'side' && value !== 'top') throw new Error('Sidebar mode must be "side" or "top".');
    if (value === 'top' && !primary) throw new Error('Top navigation requires .sidebar-primary.');
  }
  validateMode(mode);
  const previousId = sidebar.id;
  const attributes = ['aria-controls', 'aria-label', 'aria-expanded'].map(name => [name, toggle.getAttribute(name)]);
  if (!sidebar.id) {
    let id;
    do { id = 'ds-sidebar-' + ++nextSidebarId; } while (document.getElementById(id));
    sidebar.id = id;
  }
  toggle.setAttribute('aria-controls', sidebar.id);
  const dismiss = document.createElement('div');
  dismiss.className = 'sidebar-overlay-dismiss';
  dismiss.setAttribute('aria-hidden', 'true');
  app.append(dismiss);

  const narrow = window.matchMedia(narrowQuery);
  const events = new AbortController();
  const { signal } = events;
  const scrollbar = primary ? createSidebarScrollbar(sidebar, primary, signal) : null;
  const motion = primary ? createSidebarMotion(primary, signal, scrollbar.update) : null;
  let currentMode;
  let overflow;
  let sideScrollTop = primary?.scrollTop ?? 0;
  let manualCompact = false;
  let overlayOpen = false;
  let compact;
  let itemTooltipPlacement;
  const tooltipItems = [];
  const branches = primary && createSidebarBranches(primary, signal, () => {
    if (!compact) return false;
    if (narrow.matches) overlayOpen = true;
    else manualCompact = false;
    update();
    return true;
  }, scrollbar?.update, motion);

  function updateItemTooltips(placement) {
    if (!tooltips || itemTooltipPlacement === placement) return;
    for (const item of tooltipItems) tooltips.clearTooltip(item);
    tooltipItems.length = 0;
    itemTooltipPlacement = placement;
    if (!placement) return;
    const selector = placement === 'bottom'
      ? '.sidebar-secondary > .sidebar-item:has(> .sidebar-icon ~ .sidebar-label)' : '.sidebar-item';
    for (const item of sidebar.querySelectorAll(selector)) {
      tooltips.setTooltip(item, () => item.getAttribute('aria-label') || item.querySelector('.sidebar-label')?.textContent, { placement });
      tooltipItems.push(item);
    }
  }

  function update(animate = true) {
    const side = currentMode === 'side';
    const narrowSide = side && narrow.matches;
    if (side && !narrowSide && overlayOpen) {
      manualCompact = false;
      overlayOpen = false;
    }
    const nextCompact = side && (narrowSide ? !overlayOpen : manualCompact);
    app.classList.toggle('sidebar-top', !side);
    app.classList.toggle('sidebar-narrow', narrowSide);
    app.classList.toggle('sidebar-overlay-open', overlayOpen);
    const updateCompact = () => app.classList.toggle('sidebar-compact', nextCompact);
    if (motion && animate && side && compact !== undefined && compact !== nextCompact) {
      motion.run(primary.querySelectorAll(':scope > .sidebar-branch > .sidebar-subnav'), updateCompact);
    } else {
      updateCompact();
    }
    toggle.setAttribute('aria-expanded', String(!nextCompact));
    toggle.setAttribute('aria-label', nextCompact ? expandLabel : collapseLabel);
    updateItemTooltips(side ? (nextCompact ? 'right' : undefined) : 'bottom');
    compact = nextCompact;
  }

  function closeOverlay() {
    branches?.closeFlyout(true);
    overflow?.close(true);
    if (!overlayOpen) return;
    overlayOpen = false;
    update();
  }

  function setMode(value) {
    validateMode(value);
    if (value === currentMode) return;
    const focused = document.activeElement;
    motion?.finish();
    if (value === 'top') sideScrollTop = primary.scrollTop;
    else overflow?.disable();
    currentMode = value;
    overlayOpen = false;
    branches?.setMode(value);
    update(false);
    if (value === 'top') {
      tooltips?.clearTooltip(toggle);
      overflow ??= createSidebarOverflow(primary, moreLabel, signal, branches.prepareMove, motion);
      overflow.enable();
      if (sidebar.querySelector('.sidebar-header')?.contains(focused) && !focused.getClientRects().length) {
        firstSidebarEntry(primary)?.focus({ preventScroll: true });
      }
    } else {
      tooltips?.setTooltip(toggle, () => toggle.getAttribute('aria-label'), { placement: 'right' });
      if (primary) primary.scrollTop = sideScrollTop;
      if (focused === overflow?.trigger) toggle.focus({ preventScroll: true });
    }
    if (primary?.contains(focused)) {
      const parent = sidebarEntryButton(focused.closest('.sidebar-subnav')?.parentElement);
      let next = [focused, parent].find(item => item?.getClientRects().length);
      if (!next && value === 'side') next = toggle;
      if (!next && value === 'top') next = overflow.trigger.hidden ? firstSidebarEntry(primary) : overflow.trigger;
      if (document.activeElement !== next) next?.focus({ preventScroll: true });
    }
  }

  toggle.addEventListener('click', () => {
    if (currentMode !== 'side') return;
    if (narrow.matches) {
      overlayOpen = !overlayOpen;
      if (overlayOpen) toggle.focus({ preventScroll: true });
    } else {
      manualCompact = !manualCompact;
    }
    update();
  }, { signal });
  sidebar.addEventListener('click', event => {
    const item = event.target.closest('.sidebar-item');
    if (!event.defaultPrevented && item && !item.matches('.sidebar-branch-toggle, .sidebar-overflow-toggle')) closeOverlay();
  }, { signal });
  document.addEventListener('click', event => {
    if (!overlayOpen || sidebar.contains(event.target)) return;
    closeOverlay();
    if (event.target === dismiss) toggle.focus({ preventScroll: true });
  }, { capture: true, signal });
  sidebar.addEventListener('focusout', event => {
    if (overlayOpen && event.relatedTarget && !sidebar.contains(event.relatedTarget)) closeOverlay();
  }, { signal });
  sidebar.addEventListener('keydown', event => {
    if (event.key !== 'Escape' || !overlayOpen || event.defaultPrevented) return;
    event.preventDefault();
    closeOverlay();
    toggle.focus({ preventScroll: true });
  }, { signal });
  narrow.addEventListener('change', () => update(), { signal });
  setMode(mode);

  // Apply the initial width before enabling transitions.
  let frame = requestAnimationFrame(() => {
    frame = requestAnimationFrame(() => app.classList.add('sidebar-transitions-ready'));
  });
  const binding = {
    closeOverlay,
    setMode,
    destroy() {
      if (sidebarBindings.get(sidebar) !== binding) return;
      sidebarBindings.delete(sidebar);
      events.abort();
      cancelAnimationFrame(frame);
      dismiss.remove();
      overflow?.disable();
      branches?.setMode('side');
      scrollbar?.destroy();
      tooltips?.clearTooltip(toggle);
      updateItemTooltips(undefined);
      app.classList.remove('sidebar-transitions-ready', 'sidebar-compact', 'sidebar-overlay-open', 'sidebar-narrow', 'sidebar-top');
      if (currentMode === 'top' && primary) primary.scrollTop = sideScrollTop;
      for (const [name, value] of attributes) {
        if (value === null) toggle.removeAttribute(name);
        else toggle.setAttribute(name, value);
      }
      if (!previousId) sidebar.removeAttribute('id');
    }
  };
  sidebarBindings.set(sidebar, binding);
  return binding;
}

function sidebarEntryButton(entry) {
  if (entry?.matches('.sidebar-item')) return entry;
  if (entry?.matches('.sidebar-branch')) return entry.querySelector(':scope > .sidebar-branch-toggle');
}

function firstSidebarEntry(container) {
  return [...container.children].map(sidebarEntryButton)
    .find(item => item?.tabIndex >= 0 && !item.disabled && item.getClientRects().length);
}

function positionSidebarPopup(trigger, popup) {
  const gap = 4;
  const edge = 8;
  const anchor = trigger.getBoundingClientRect();
  const viewport = document.documentElement;
  const below = viewport.clientHeight - anchor.bottom - gap - edge;
  const above = anchor.top - gap - edge;
  const useAbove = popup.scrollHeight + 2 > below && above > below;
  popup.style.maxHeight = `${Math.max(0, useAbove ? above : below)}px`;
  const { width, height } = popup.getBoundingClientRect();
  const left = getComputedStyle(trigger).direction === 'rtl' ? anchor.right - width : anchor.left;
  popup.style.left = `${Math.max(edge, Math.min(left, viewport.clientWidth - edge - width))}px`;
  popup.style.top = `${useAbove ? anchor.top - gap - height : anchor.bottom + gap}px`;
  popup.classList.toggle('sidebar-popup-above', useAbove);
}

function createSidebarMotion(primary, signal, updateScrollbar) {
  const preference = matchMedia('(prefers-reduced-motion: no-preference)');
  const duration = 200;
  const panels = new Map();
  const marker = document.createElement('span');
  marker.className = 'sidebar-moving-marker';
  marker.setAttribute('aria-hidden', 'true');
  let move;
  let frame = 0;

  function selectedMarker(scroller) {
    const selected = scroller.querySelector(`.sidebar-subnav ${sidebarCurrentItem}`);
    if (!selected) return;
    const panel = selected.closest('.sidebar-subnav');
    const branch = panel.parentElement;
    const item = panel.hidden || primary.closest('.sidebar-compact') ? sidebarEntryButton(branch) : selected;
    if (item?.getClientRects().length) return { item, branch, scroller };
  }

  function markerPoint(item, scroller) {
    const bounds = item.getBoundingClientRect();
    const viewport = scroller.getBoundingClientRect();
    return {
      x: bounds.left - viewport.left + scroller.scrollLeft - scroller.clientLeft,
      y: bounds.top + bounds.height / 2 - viewport.top + scroller.scrollTop - scroller.clientTop
    };
  }

  function placeMarker(point) {
    marker.style.transform = `translate(${point.x}px, ${point.y}px) translateY(-50%)`;
  }

  function clearMarker() {
    if (!move) return;
    move.branch.classList.remove('sidebar-marker-moving');
    marker.remove();
    move = undefined;
  }

  function finishPanel(panel, state) {
    panels.delete(panel);
    state.animation.cancel();
    panel.classList.remove('sidebar-subnav-animating');
    panel.inert = state.inert;
  }

  function tick(time) {
    frame = 0;
    if (move) {
      const progress = Math.max(0, (time - move.started) / duration);
      if (progress >= 1 || selectedMarker(move.scroller)?.item !== move.item) {
        clearMarker();
      } else {
        // The destination can move while another panel changes height.
        const to = markerPoint(move.item, move.scroller);
        const eased = 1 - (1 - progress) ** 3;
        move.point = {
          x: move.from.x + (to.x - move.from.x) * eased,
          y: move.from.y + (to.y - move.from.y) * eased
        };
        placeMarker(move.point);
      }
    }
    updateScrollbar();
    if (move || panels.size) frame = requestAnimationFrame(tick);
  }

  function finish() {
    cancelAnimationFrame(frame);
    frame = 0;
    clearMarker();
    for (const [panel, state] of panels) finishPanel(panel, state);
    updateScrollbar();
  }

  function run(affected, change, scroller = primary) {
    if (!preference.matches || !primary.animate) {
      change();
      return;
    }
    const previous = selectedMarker(scroller);
    const from = previous && (move?.item === previous.item ? move.point : markerPoint(previous.item, scroller));
    // Sample the current frame so reversing a panel doesn't jump to an endpoint.
    const starts = [...affected].map(panel => {
      const height = panel.getBoundingClientRect().height;
      const opacity = height ? getComputedStyle(panel).opacity : '0';
      return { panel, height, opacity };
    });
    for (const { panel } of starts) {
      const state = panels.get(panel);
      if (state) finishPanel(panel, state);
    }
    change();
    const sizes = starts.map(start => ({ ...start, target: start.panel.getBoundingClientRect().height }));
    const next = selectedMarker(scroller);
    const started = document.timeline.currentTime ?? performance.now();
    for (const { panel, height, opacity, target } of sizes) {
      if (Math.abs(height - target) < 0.5) continue;
      const inert = panel.inert;
      if (!target) panel.inert = true;
      panel.classList.add('sidebar-subnav-animating');
      const animation = panel.animate([
        { height: `${height}px`, opacity },
        { height: `${target}px`, opacity: target ? '1' : '0' }
      ], { duration, easing: 'cubic-bezier(0.22, 1, 0.36, 1)', fill: 'both' });
      animation.startTime = started;
      const state = { animation, inert };
      panels.set(panel, state);
      animation.onfinish = () => {
        if (panels.get(panel) !== state) return;
        finishPanel(panel, state);
        updateScrollbar();
      };
    }
    if (previous && next && previous.item !== next.item && previous.branch === next.branch) {
      clearMarker();
      move = { ...next, from, point: from, started };
      next.branch.classList.add('sidebar-marker-moving');
      placeMarker(from);
      scroller.append(marker);
    }
    if (!frame && (move || panels.size)) frame = requestAnimationFrame(tick);
  }

  preference.addEventListener('change', () => { if (!preference.matches) finish(); }, { signal });
  signal.addEventListener('abort', finish, { once: true });
  return { run, finish };
}

function createSidebarBranches(primary, signal, revealCompact, updateScrollbar, motion) {
  const sideExpanded = new Map();
  let mode = 'side';
  let flyout;

  function branchParts(branch) {
    if (branch?.parentNode !== primary && !branch?.parentElement?.matches('.sidebar-overflow')) return;
    const trigger = sidebarEntryButton(branch);
    const panel = branch?.querySelector(':scope > .sidebar-subnav');
    if (trigger && panel?.id && trigger.getAttribute('aria-controls') === panel.id) return { trigger, panel };
  }

  function setExpanded({ trigger, panel }, expanded, animate = false) {
    const apply = () => {
      panel.hidden = !expanded;
      trigger.setAttribute('aria-expanded', String(expanded));
    };
    if (animate) motion.run([panel], apply, panel.closest('.sidebar-overflow') || primary);
    else apply();
    if (mode === 'side') updateScrollbar?.();
  }

  function position() {
    if (flyout) positionSidebarPopup(flyout.trigger, flyout.panel);
  }

  function closeFlyout(restoreFocus = false) {
    if (!flyout) return;
    const parts = flyout;
    flyout = undefined;
    const hadFocus = parts.panel.contains(document.activeElement);
    parts.panel.hidePopover?.();
    parts.panel.removeAttribute('popover');
    parts.panel.classList.remove('sidebar-branch-flyout', 'sidebar-popup-above');
    parts.panel.style.removeProperty('top');
    parts.panel.style.removeProperty('left');
    parts.panel.style.removeProperty('max-height');
    setExpanded(parts, false);
    if (restoreFocus && hadFocus) parts.trigger.focus({ preventScroll: true });
  }

  function toggleBranch(branch, parts) {
    if (mode === 'top' && branch.parentNode === primary) {
      if (flyout?.trigger === parts.trigger) {
        closeFlyout(true);
        return;
      }
      closeFlyout();
      flyout = parts;
      parts.panel.classList.add('sidebar-branch-flyout');
      setExpanded(parts, true);
      if (parts.panel.showPopover) {
        parts.panel.popover = 'manual';
        parts.panel.showPopover();
      }
      position();
      firstSidebarEntry(parts.panel)?.focus();
    } else {
      const wasCompact = mode === 'side' && revealCompact();
      if (!wasCompact || parts.panel.hidden) setExpanded(parts, parts.panel.hidden, true);
    }
  }

  primary.addEventListener('click', event => {
    if (event.defaultPrevented) return;
    const trigger = event.target.closest('.sidebar-branch-toggle');
    const branch = trigger?.parentElement;
    const parts = branchParts(branch);
    if (parts) toggleBranch(branch, parts);
  }, { signal });

  primary.addEventListener('keydown', event => {
    if (event.defaultPrevented) return;
    const trigger = event.target.closest('.sidebar-branch-toggle');
    const branch = trigger?.parentElement;
    if (event.key === 'ArrowDown' && mode === 'top') {
      const parts = branchParts(branch);
      if (!parts) return;
      event.preventDefault();
      if (parts.panel.hidden) toggleBranch(branch, parts);
      firstSidebarEntry(parts.panel)?.focus({ preventScroll: true });
    } else if (event.key === 'Escape') {
      const parts = branchParts(event.target.closest('.sidebar-subnav')?.parentElement || branch);
      if (!parts || parts.panel.hidden || parts.panel.inert || !parts.panel.getClientRects().length) return;
      event.preventDefault();
      if (flyout?.trigger === parts.trigger) closeFlyout();
      else setExpanded(parts, false, true);
      parts.trigger.focus({ preventScroll: true });
    }
  }, { signal });

  const dismissOutside = event => {
    if (flyout && !flyout.trigger.contains(event.target) && !flyout.panel.contains(event.target)) closeFlyout();
  };
  document.addEventListener('pointerdown', dismissOutside, { capture: true, signal });
  document.addEventListener('focusin', dismissOutside, { signal });
  document.addEventListener('scroll', position, { capture: true, signal });
  window.addEventListener('resize', position, { signal });

  return {
    closeFlyout,
    setMode(value) {
      if (mode === value) return;
      closeFlyout();
      mode = value;
      if (mode === 'top') {
        for (const branch of primary.children) {
          const parts = branchParts(branch);
          if (!parts) continue;
          sideExpanded.set(branch, !parts.panel.hidden);
          setExpanded(parts, false);
        }
      } else {
        for (const branch of primary.children) {
          const parts = branchParts(branch);
          if (parts) setExpanded(parts, sideExpanded.get(branch) ?? !parts.panel.hidden);
        }
        sideExpanded.clear();
      }
    },
    prepareMove(branch, intoOverflow) {
      const parts = branchParts(branch);
      if (!parts) return;
      if (flyout?.trigger === parts.trigger) closeFlyout();
      else if (!intoOverflow) {
        if (parts.panel.classList.contains('sidebar-subnav-animating') || branch.classList.contains('sidebar-marker-moving')) motion.finish();
        setExpanded(parts, false);
      }
    }
  };
}

function createSidebarOverflow(primary, label, signal, prepareMove, motion) {
  const trigger = document.createElement('button');
  trigger.type = 'button';
  trigger.className = 'sidebar-item sidebar-overflow-toggle';
  trigger.setAttribute('aria-label', label);
  trigger.setAttribute('aria-expanded', 'false');
  const icon = document.createElement('span');
  icon.setAttribute('aria-hidden', 'true');
  icon.textContent = '⋯';
  trigger.append(icon);

  const popup = document.createElement('div');
  popup.className = 'sidebar-overflow';
  popup.hidden = true;
  do { popup.id = 'ds-sidebar-overflow-' + ++nextSidebarId; } while (document.getElementById(popup.id));
  trigger.setAttribute('aria-controls', popup.id);

  const slots = new Map();
  const entrySelector = '.sidebar-item, .sidebar-group-label, .sidebar-branch';
  let frame = 0;
  let enabled = false;

  function position() {
    if (!popup.hidden) positionSidebarPopup(trigger, popup);
  }

  function close(restoreFocus = false) {
    if (popup.hidden) return;
    const hadFocus = popup.contains(document.activeElement);
    motion.finish();
    popup.hidePopover?.();
    popup.removeAttribute('popover');
    popup.hidden = true;
    trigger.setAttribute('aria-expanded', 'false');
    if (restoreFocus && hadFocus && !trigger.hidden) trigger.focus({ preventScroll: true });
  }

  function open() {
    if (trigger.hidden || !popup.hidden) return;
    popup.hidden = false;
    if (popup.showPopover) {
      popup.popover = 'manual';
      popup.showPopover();
    }
    trigger.setAttribute('aria-expanded', 'true');
    position();
    firstSidebarEntry(popup)?.focus();
  }

  function layout() {
    const focused = document.activeElement;
    const oldFirstItem = [...popup.children].map(sidebarEntryButton).find(item => item && !item.hidden && !item.disabled);
    // Comments retain the original order, including when an app updates its items.
    for (const [slot, item] of slots) {
      if (slot.parentNode === primary && item.parentNode === popup) continue;
      if (item.parentNode === popup) item.remove();
      slot.remove();
      slots.delete(slot);
    }
    if (primary.lastChild !== popup || popup.previousSibling !== trigger) primary.append(trigger, popup);
    const entries = [...primary.childNodes].flatMap(node => {
      const item = slots.get(node) || node;
      return item !== trigger && item.matches?.(entrySelector) ? [{ node, item }] : [];
    });

    // Measure the real items in their horizontal style, including the ones in the menu.
    primary.classList.add('sidebar-measuring');
    const available = primary.getBoundingClientRect().width;
    const triggerWidth = trigger.getBoundingClientRect().width;
    const visible = entries.map(({ item }) => ({ item, width: item.getBoundingClientRect().width }))
      .filter(({ width }) => width > 0);
    primary.classList.remove('sidebar-measuring');

    let split = visible.length;
    if (visible.reduce((total, entry) => total + entry.width, 0) > available + 0.01) {
      let remaining = available - triggerWidth;
      split = 0;
      while (split < visible.length && (remaining -= visible[split].width) >= -0.01) split++;
      // Keep a group heading next to at least its first item.
      while (split > 0 && visible[split - 1].item.matches('.sidebar-group-label')) split--;
    }
    const hiddenItems = new Set(visible.slice(split).map(({ item }) => item));
    let nextItem = null;
    for (const { node, item } of entries.reverse()) {
      if (hiddenItems.has(item)) {
        if (node === item) {
          const slot = document.createComment('sidebar item');
          item.before(slot);
          slots.set(slot, item);
        }
        if (item.parentNode !== popup) prepareMove(item, true);
        if (item.parentNode !== popup || item.nextSibling !== nextItem) popup.insertBefore(item, nextItem);
        nextItem = item;
      } else if (node !== item) {
        prepareMove(item, false);
        node.replaceWith(item);
        slots.delete(node);
      }
    }
    trigger.hidden = !popup.querySelector('.sidebar-item');
    trigger.classList.toggle('active', Boolean(popup.querySelector(sidebarCurrentItem)));
    if (trigger.hidden) close();
    else position();

    if (focused === trigger && trigger.hidden) {
      const nextFocus = oldFirstItem?.getClientRects().length ? oldFirstItem : firstSidebarEntry(primary);
      nextFocus?.focus({ preventScroll: true });
    } else if (focused !== document.activeElement) {
      const entry = entries.find(({ item }) => item.contains(focused));
      const target = popup.hidden && popup.contains(focused) ? trigger
        : focused?.getClientRects().length ? focused : sidebarEntryButton(entry?.item);
      if (entry) target?.focus({ preventScroll: true });
    }
    mutations.takeRecords();
  }

  function schedule() {
    if (!enabled || frame) return;
    frame = requestAnimationFrame(() => {
      frame = 0;
      layout();
    });
  }

  const resizes = new ResizeObserver(schedule);
  const popupResizes = new ResizeObserver(position);
  const mutations = new MutationObserver(records => {
    // Positioning the popover changes its inline style and doesn't affect item widths.
    if (records.some(record => record.target !== popup || record.type === 'childList')) schedule();
  });
  trigger.addEventListener('click', () => popup.hidden ? open() : close(true), { signal });
  primary.addEventListener('keydown', event => {
    if (event.defaultPrevented) return;
    if (event.key === 'Escape' && !popup.hidden) {
      event.preventDefault();
      close(true);
    } else if (event.key === 'ArrowDown' && event.target === trigger && popup.hidden) {
      event.preventDefault();
      open();
    }
  }, { signal });
  const dismissOutside = event => {
    if (!trigger.contains(event.target) && !popup.contains(event.target)) close();
  };
  document.addEventListener('pointerdown', dismissOutside, { capture: true, signal });
  document.addEventListener('focusin', dismissOutside, { signal });
  document.addEventListener('scroll', position, { capture: true, signal });
  window.addEventListener('resize', schedule, { signal });
  document.fonts?.addEventListener('loadingdone', schedule, { signal });

  return {
    trigger,
    close,
    enable() {
      enabled = true;
      layout();
      resizes.observe(primary);
      popupResizes.observe(popup);
      mutations.observe(primary, { attributes: true, childList: true, characterData: true, subtree: true });
    },
    disable() {
      enabled = false;
      cancelAnimationFrame(frame);
      frame = 0;
      resizes.disconnect();
      popupResizes.disconnect();
      mutations.disconnect();
      const focused = popup.contains(document.activeElement) ? document.activeElement : null;
      close();
      for (const [slot, item] of slots) {
        if (slot.parentNode === primary && item.parentNode === popup) slot.replaceWith(item);
        else slot.remove();
      }
      slots.clear();
      trigger.remove();
      popup.remove();
      focused?.focus({ preventScroll: true });
    }
  };
}

function createSidebarScrollbar(sidebar, primary, signal) {
  const scrollbar = document.createElement('div');
  scrollbar.className = 'sidebar-scrollbar';
  scrollbar.hidden = true;
  scrollbar.setAttribute('aria-hidden', 'true');
  const thumb = document.createElement('div');
  thumb.className = 'sidebar-scrollbar-thumb';
  scrollbar.appendChild(thumb);
  sidebar.appendChild(scrollbar);

  let frame = 0;
  const update = () => {
    window.cancelAnimationFrame(frame);
    frame = window.requestAnimationFrame(() => {
      const viewportHeight = primary.clientHeight;
      const scrollRange = primary.scrollHeight - viewportHeight;
      scrollbar.hidden = scrollRange <= 1;
      if (scrollbar.hidden) return;
      const thumbHeight = Math.max(24, viewportHeight * viewportHeight / primary.scrollHeight);
      const thumbTop = scrollRange > 0 ? primary.scrollTop / scrollRange * (viewportHeight - thumbHeight) : 0;
      scrollbar.style.top = `${primary.offsetTop}px`;
      scrollbar.style.height = `${viewportHeight}px`;
      thumb.style.height = `${thumbHeight}px`;
      thumb.style.transform = `translateY(${thumbTop}px)`;
    });
  };

  primary.addEventListener('scroll', update, { passive: true, signal });
  primary.addEventListener('transitionend', update, { signal });
  const observer = new ResizeObserver(update);
  observer.observe(primary);

  scrollbar.addEventListener('pointerdown', event => {
    if (event.target === thumb) return;
    const bounds = scrollbar.getBoundingClientRect();
    const thumbHeight = thumb.getBoundingClientRect().height;
    const ratio = Math.max(0, Math.min(1,
      (event.clientY - bounds.top - thumbHeight / 2) / (bounds.height - thumbHeight)
    ));
    primary.scrollTop = ratio * (primary.scrollHeight - primary.clientHeight);
  }, { signal });

  let dragPointerId = null;
  let dragStartY = 0;
  let dragStartScrollTop = 0;
  thumb.addEventListener('pointerdown', event => {
    event.preventDefault();
    dragPointerId = event.pointerId;
    dragStartY = event.clientY;
    dragStartScrollTop = primary.scrollTop;
    thumb.classList.add('is-dragging');
    thumb.setPointerCapture(event.pointerId);
  }, { signal });
  thumb.addEventListener('pointermove', event => {
    if (event.pointerId !== dragPointerId) return;
    const thumbRange = scrollbar.clientHeight - thumb.clientHeight;
    const scrollRange = primary.scrollHeight - primary.clientHeight;
    if (thumbRange > 0)
      primary.scrollTop = dragStartScrollTop + (event.clientY - dragStartY) / thumbRange * scrollRange;
  }, { signal });
  const stopScrollbarDrag = event => {
    if (event.pointerId !== dragPointerId) return;
    dragPointerId = null;
    thumb.classList.remove('is-dragging');
  };
  thumb.addEventListener('pointerup', stopScrollbarDrag, { signal });
  thumb.addEventListener('pointercancel', stopScrollbarDrag, { signal });

  update();
  return {
    update,
    destroy() {
      window.cancelAnimationFrame(frame);
      observer.disconnect();
      scrollbar.remove();
    }
  };
}

window.DesktopUIKit = window.DesktopSettings = Object.assign(window.DesktopUIKit || window.DesktopSettings || {}, { bindSidebar });
})();
