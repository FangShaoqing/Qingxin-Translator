/**
 * Qingxin Translator - Shared UI component behaviors.
 * Native <select> elements are enhanced in-place into styled listboxes so all
 * dropdowns use the same visual language as the rest of the app.
 */

const selectControllers = new WeakMap();
let openController = null;
let portalMenu = null;
let menuAnimToken = 0;

function getPortalMenu() {
    if (portalMenu) return portalMenu;
    portalMenu = document.createElement('div');
    portalMenu.className = 'qx-select-menu';
    portalMenu.id = 'qx-select-portal';
    portalMenu.setAttribute('role', 'listbox');
    portalMenu.hidden = true;
    document.body.appendChild(portalMenu);
    return portalMenu;
}

function closeOpenSelect(restoreFocus = false) {
    if (!openController) return;
    const controller = openController;
    openController = null;
    controller.close(restoreFocus);
}

export function refreshSelect(select) {
    const controller = select && selectControllers.get(select);
    if (controller) controller.sync();
}

export function initSelects(root = document) {
    root.querySelectorAll('select:not([data-qx-select])').forEach(enhanceSelect);
}

function enhanceSelect(select) {
    if (!select || selectControllers.has(select) || select.multiple) return;

    const wrapper = document.createElement('div');
    wrapper.className = 'qx-select';
    Array.from(select.classList).forEach((cls) => {
        if (cls !== 'qx-select') wrapper.classList.add(cls);
    });
    select.classList.remove('qx-select');
    select.parentNode.insertBefore(wrapper, select);
    wrapper.appendChild(select);
    select.classList.add('qx-select-native');
    select.dataset.qxSelect = 'true';

    const trigger = document.createElement('button');
    trigger.type = 'button';
    trigger.className = 'qx-select-trigger';
    trigger.setAttribute('aria-haspopup', 'listbox');
    trigger.setAttribute('aria-expanded', 'false');
    if (select.id) trigger.id = select.id + '-trigger';
    const labelText = select.getAttribute('aria-label') || '';
    if (labelText) trigger.setAttribute('aria-label', labelText);

    const valueSpan = document.createElement('span');
    valueSpan.className = 'qx-select-value';
    const chevron = document.createElement('span');
    chevron.className = 'qx-select-chevron';
    chevron.setAttribute('aria-hidden', 'true');
    trigger.appendChild(valueSpan);
    trigger.appendChild(chevron);
    wrapper.appendChild(trigger);

    // Keep associated <label for="..."> pointing at the visible control.
    if (select.id) {
        document.querySelectorAll(`label[for="${select.id}"]`).forEach((label) => {
            label.setAttribute('for', trigger.id);
        });
    }

    const state = {
        activeIndex: -1,
        options: [],
        isOpen: false,
        closeTimer: null,
        trigger,
        wrapper,
        nativeValue: Object.getOwnPropertyDescriptor(HTMLSelectElement.prototype, 'value'),
        sync() {
            if (state.isOpen) state.close();
            state.options = Array.from(select.options);
            const selected = select.options[select.selectedIndex];
            valueSpan.textContent = selected ? selected.textContent : '';
            trigger.disabled = !!select.disabled;
            trigger.setAttribute('aria-label', select.getAttribute('aria-label') || labelText);
        },
        open() {
            if (select.disabled) return;
            closeOpenSelect();
            if (state.closeTimer) {
                clearTimeout(state.closeTimer);
                state.closeTimer = null;
            }
            openController = state;
            state.isOpen = true;
            state.options = Array.from(select.options);
            state.activeIndex = Math.max(0, select.selectedIndex);
            wrapper.classList.add('open');
            trigger.setAttribute('aria-expanded', 'true');

            const menu = getPortalMenu();
            menuAnimToken += 1;
            menu.textContent = '';
            menu.hidden = false;
            menu.classList.remove('closing');
            menu.classList.remove('open');
            void menu.offsetWidth;
            menu.classList.add('open');
            const hasGroups = Array.from(select.children)
                .some((child) => child.tagName === 'OPTGROUP');
            menu.classList.toggle('has-groups', hasGroups);
            let optionIndex = 0;
            const appendOption = (option) => {
                const index = optionIndex;
                optionIndex += 1;
                const item = document.createElement('div');
                item.className = 'qx-select-option';
                item.setAttribute('role', 'option');
                item.dataset.index = String(index);
                item.textContent = option.textContent;
                if (option.disabled) {
                    item.classList.add('disabled');
                    item.setAttribute('aria-disabled', 'true');
                }
                if (index === select.selectedIndex) {
                    item.classList.add('selected');
                    item.setAttribute('aria-selected', 'true');
                } else {
                    item.setAttribute('aria-selected', 'false');
                }
                if (index === state.activeIndex) item.classList.add('active');
                item.addEventListener('click', (e) => {
                    e.stopPropagation();
                    if (option.disabled) return;
                    state.choose(index);
                });
                menu.appendChild(item);
            };
            Array.from(select.children).forEach((child) => {
                if (child.tagName === 'OPTGROUP') {
                    const label = document.createElement('div');
                    label.className = 'qx-select-group-label';
                    label.setAttribute('role', 'presentation');
                    label.textContent = child.label || '';
                    menu.appendChild(label);
                    Array.from(child.children).forEach((option) => {
                        if (option.tagName === 'OPTION') appendOption(option);
                    });
                } else if (child.tagName === 'OPTION') {
                    appendOption(child);
                }
            });

            state.position();
            menu.scrollTop = 0;
            const activeEl = menu.querySelector('.qx-select-option.active');
            if (activeEl) activeEl.scrollIntoView({ block: 'nearest', inline: 'nearest' });
        },
        position() {
            const menu = getPortalMenu();
            const keepScroll = menu.scrollTop;
            const rect = trigger.getBoundingClientRect();
            const viewportW = window.innerWidth;
            const viewportH = window.innerHeight;
            const margin = 8;
            menu.style.width = 'max-content';
            const contentWidth = Math.ceil(menu.getBoundingClientRect().width) + 4;
            const width = Math.min(Math.max(rect.width, contentWidth, 132), viewportW - margin * 2);
            menu.style.width = width + 'px';
            menu.style.left = Math.max(margin, Math.min(rect.left, viewportW - width - margin)) + 'px';
            menu.style.maxHeight = 'none';
            // offsetHeight is layout height (border-box, ignores the open scale animation)
            // and +1px keeps subpixel rounding from triggering a phantom scrollbar.
            const naturalH = Math.min(menu.offsetHeight + 1, 420);
            const belowTop = rect.bottom + 4;
            const belowSpace = Math.max(0, viewportH - margin - belowTop);
            const aboveSpace = Math.max(0, rect.top - 4 - margin);

            // Keep the menu inside the current window viewport and never resize the
            // main window: lack of height simply scrolls inside the dropdown.
            let placement = 'below';
            let maxHeight = Math.min(naturalH, Math.max(40, belowSpace));
            if (belowSpace < naturalH && aboveSpace > belowSpace) {
                placement = 'above';
                maxHeight = Math.min(naturalH, Math.max(40, aboveSpace));
            }

            menu.style.maxHeight = maxHeight + 'px';
            menu.scrollTop = keepScroll;
            let top = placement === 'above' ? rect.top - 4 - maxHeight : belowTop;
            const maxTop = Math.max(margin, viewportH - margin - maxHeight);
            if (top > maxTop) top = maxTop;
            if (top < margin) top = margin;
            menu.style.top = top + 'px';
            menu.style.transformOrigin = placement === 'above' ? 'center bottom' : 'center top';
        },
        highlight(index) {
            if (!state.options.length) return;
            state.activeIndex = (index + state.options.length) % state.options.length;
            const menu = getPortalMenu();
            menu.querySelectorAll('.qx-select-option').forEach((el, i) => {
                el.classList.toggle('active', i === state.activeIndex);
            });
            const activeEl = menu.querySelector('.qx-select-option.active');
            if (activeEl) activeEl.scrollIntoView({ block: 'nearest' });
        },
        choose(index) {
            const option = select.options[index];
            if (!option || option.disabled) return;
            state.nativeValue.set.call(select, option.value);
            state.close(true);
            select.dispatchEvent(new Event('change', { bubbles: true }));
        },
        close(restoreFocus = false) {
            const menu = getPortalMenu();
            if (state.isOpen) {
                state.isOpen = false;
                wrapper.classList.remove('open');
                trigger.setAttribute('aria-expanded', 'false');
                menu.classList.remove('open');
                if (menu.classList.contains('closing')) state.closeTimer && clearTimeout(state.closeTimer);
                menu.classList.add('closing');
                const animToken = ++menuAnimToken;
                state.closeTimer = setTimeout(() => {
                    state.closeTimer = null;
                    if (state.isOpen) return;
                    if (menuAnimToken !== animToken) return;
                    if (openController || menu.classList.contains('open')) return;
                    menu.classList.remove('closing');
                    menu.hidden = true;
                    menu.textContent = '';
                }, 115);
            }
            if (openController === state) openController = null;
            if (restoreFocus) trigger.focus();
        }
    };

    selectControllers.set(select, state);

    // Intercept programmatic select.value assignments from app code.
    try {
        Object.defineProperty(select, 'value', {
            configurable: true,
            get() { return state.nativeValue.get.call(select); },
            set(v) {
                state.nativeValue.set.call(select, v);
                const selected = select.options[select.selectedIndex];
                valueSpan.textContent = selected ? selected.textContent : '';
            }
        });
    } catch (e) {}

    trigger.addEventListener('click', (e) => {
        e.stopPropagation();
        if (state.isOpen) state.close(true);
        else state.open();
    });

    trigger.addEventListener('keydown', (e) => {
        if (['ArrowDown', 'ArrowUp', 'Enter', ' ', 'Escape', 'Tab', 'Home', 'End'].includes(e.key)) {
            e.stopPropagation();
        }
        if (e.key === 'ArrowDown' || e.key === 'ArrowUp') {
            e.preventDefault();
            if (!state.isOpen) state.open();
            else state.highlight(state.activeIndex + (e.key === 'ArrowDown' ? 1 : -1));
        } else if (e.key === 'Enter' || e.key === ' ') {
            e.preventDefault();
            if (!state.isOpen) state.open();
            else if (state.activeIndex >= 0) state.choose(state.activeIndex);
        } else if (e.key === 'Escape' && state.isOpen) {
            e.preventDefault();
            e.stopPropagation();
            state.close(true);
        } else if (e.key === 'Tab' && state.isOpen) {
            state.close();
        } else if (e.key === 'Home' && state.isOpen) {
            e.preventDefault();
            state.highlight(0);
        } else if (e.key === 'End' && state.isOpen) {
            e.preventDefault();
            state.highlight(state.options.length - 1);
        }
    });

    select.addEventListener('change', () => {
        const selected = select.options[select.selectedIndex];
        valueSpan.textContent = selected ? selected.textContent : '';
    });

    const observer = new MutationObserver(() => state.sync());
    observer.observe(select, {
        childList: true,
        subtree: true,
        characterData: true,
        attributes: true,
        attributeFilter: ['disabled', 'aria-label', 'class'],
    });

    state.sync();
}

document.addEventListener('pointerdown', (e) => {
    if (!openController) return;
    const menu = getPortalMenu();
    const trigger = openController && openController.trigger;
    if (menu.contains(e.target)) return;
    if (trigger && trigger.contains(e.target)) return;
    closeOpenSelect();
});

document.addEventListener('keydown', (e) => {
    if (!openController) return;
    if (e.key === 'Escape') {
        e.preventDefault();
        closeOpenSelect(true);
    } else if (e.key === 'ArrowDown') {
        e.preventDefault();
        openController.highlight(openController.activeIndex + 1);
    } else if (e.key === 'ArrowUp') {
        e.preventDefault();
        openController.highlight(openController.activeIndex - 1);
    } else if (e.key === 'Enter') {
        e.preventDefault();
        if (openController.activeIndex >= 0) openController.choose(openController.activeIndex);
    } else if (e.key === 'Tab') {
        closeOpenSelect();
    }
});

window.addEventListener('resize', () => {
    if (openController) openController.position();
});

window.addEventListener('scroll', (e) => {
    if (!openController) return;
    const target = e.target;
    // Scrolling the dropdown menu itself must not re-run position(): that
    // temporarily clears maxHeight and makes the list jump/shift sideways.
    if (target === portalMenu || (portalMenu && target instanceof Node && portalMenu.contains(target))) return;
    if (target instanceof Node && openController.wrapper.contains(target)) return;
    openController.position();
}, true);

// Expose for debugging / manual refresh from other modules.
window.__qxRefreshSelects = () => {
    document.querySelectorAll('select[data-qx-select]').forEach(refreshSelect);
};
