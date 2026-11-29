(function() {
    'use strict';

    // Prevent double-initialization
    if (window.FilterableList) return;

    function controlsFor(attribute, listName) {
        return Array.from(document.querySelectorAll(`[${attribute}]`)).filter(control =>
            !control.hasAttribute('data-filter-list') || control.dataset.filterList === listName
        );
    }

    // When several controls of one kind target the same field, the last active one wins.
    function readLast(controls, read) {
        let value;
        for (const control of controls) {
            value = read(control) ?? value;
        }
        return value;
    }

    function readCheckboxes(controls) {
        const values = [];
        let mode = 'all';
        for (const control of controls) {
            if (control.checked) values.push(control.value);
            const modeContainer = control.closest('[data-filter-mode]');
            if (modeContainer) mode = modeContainer.dataset.filterMode || 'all';
        }
        return values.length ? { values, mode } : undefined;
    }

    function matchCheckboxes(item, field, { values, mode }) {
        function matches(value) {
            const capitalized = value.charAt(0).toUpperCase() + value.slice(1);
            return item.dataset[field] === value
                || [`${field}${capitalized}`, `${field}_${value}`, `${field}-${value}`]
                    .some(key => item.dataset[key] === 'true');
        }

        if (mode === 'any') return values.some(matches);
        if (mode === 'none') return !values.some(matches);
        return values.every(matches);
    }

    function clearValue(control) {
        control.value = '';
    }

    const filterKinds = [
        {
            attribute: 'data-filter-input',
            event: 'input',
            read: controls => readLast(controls, input => input.value.toLowerCase().trim() || undefined),
            match: (item, field, query) => (item.dataset[field] || '').toLowerCase().includes(query),
            clear: clearValue
        },
        {
            attribute: 'data-filter-select',
            event: 'change',
            read: controls => readLast(controls, select => select.value ? {
                value: select.value,
                token: select.dataset.filterMatch === 'token'
            } : undefined),
            match: (item, field, filter) => {
                const value = item.dataset[field] || '';
                return filter.token ? value.split(/\s+/).includes(filter.value) : value === filter.value;
            },
            clear: clearValue
        },
        {
            attribute: 'data-filter-checkbox',
            event: 'change',
            read: readCheckboxes,
            match: matchCheckboxes,
            clear: control => { control.checked = false; }
        },
        {
            attribute: 'data-filter-max',
            event: 'input',
            read: controls => readLast(controls, input => {
                const value = input.value.trim();
                return value ? parseInt(value, 10) : undefined;
            }),
            match: (item, field, maximum) => !(parseInt(item.dataset[field] || '0', 10) > maximum),
            clear: clearValue
        }
    ];

    class FilterableListManager {
        constructor() {
            this.lists = Object.create(null);
        }

        init() {
            this.lists = Object.create(null);
            document.querySelectorAll('[data-filterable-list]').forEach(container =>
                this.registerList(container)
            );
        }

        registerList(container) {
            const listName = container.dataset.filterableList;
            if (!listName) return;

            const items = Array.from(container.querySelectorAll('[data-filterable-item]')).filter(
                item => item.closest('[data-filterable-list]') === container
            );
            if (!items.length) return;

            const filters = filterKinds.map(kind => ({
                kind,
                controls: controlsFor(kind.attribute, listName)
            }));
            this.lists[listName] = {
                container,
                items,
                filters,
                counts: controlsFor('data-filter-count', listName),
                emptyStates: controlsFor('data-filter-no-results', listName)
            };

            this.updateFilters(listName);
        }

        collectFilters(list) {
            const filters = [];
            for (const { kind, controls } of list.filters) {
                const byField = new Map();
                for (const control of controls) {
                    const field = control.getAttribute(kind.attribute);
                    if (!byField.has(field)) byField.set(field, []);
                    byField.get(field).push(control);
                }
                for (const [field, fieldControls] of byField) {
                    const value = kind.read(fieldControls);
                    if (value !== undefined) filters.push({ kind, field, value });
                }
            }
            return filters;
        }

        updateFilters(listName) {
            const list = this.lists[listName];
            if (!list?.container.isConnected) return;

            const filters = this.collectFilters(list);
            let visibleCount = 0;
            for (const item of list.items) {
                const show = filters.every(({ kind, field, value }) => kind.match(item, field, value));
                item.style.display = show ? '' : 'none';
                if (show) visibleCount++;
            }
            const totalCount = list.items.length;

            for (const count of list.counts) {
                count.textContent = `${visibleCount} of ${totalCount} shown`;
            }

            const empty = visibleCount === 0 && totalCount > 0;
            for (const message of list.emptyStates) {
                message.hidden = !empty;
                message.style.display = empty ? '' : 'none';
            }
        }

        hasActiveFilters(list) {
            return this.collectFilters(list).length > 0;
        }

        clearFilters(listName) {
            const lists = (listName === undefined ? Object.values(this.lists) : [this.lists[listName]])
                .filter(list => list?.container.isConnected);
            if (!lists.length) return;

            for (const list of lists) {
                for (const { kind, controls } of list.filters) {
                    controls.forEach(kind.clear);
                }
            }

            // A cleared control may be shared with other lists.
            this.refresh();
        }

        // Public API for external access
        refresh(listName) {
            if (listName) {
                this.updateFilters(listName);
            } else {
                Object.keys(this.lists).forEach(name => this.updateFilters(name));
            }
        }

        getVisibleItems(listName) {
            const list = this.lists[listName];
            if (!list?.container.isConnected) return [];
            return list.items.filter(item => item.style.display !== 'none');
        }
    }

    const manager = new FilterableListManager();
    window.FilterableList = manager;

    const init = () => manager.init();

    // Delegate once so replacing lists or filter bars cannot leave extra listeners.
    function onFilterEvent(event) {
        const control = event.target;
        if (!filterKinds.some(kind => kind.event === event.type && control.hasAttribute?.(kind.attribute))) {
            return;
        }
        if (control.hasAttribute('data-filter-list')) {
            manager.updateFilters(control.dataset.filterList);
        } else {
            manager.refresh();
        }
    }

    for (const event of new Set(filterKinds.map(kind => kind.event))) {
        document.addEventListener(event, onFilterEvent);
    }

    document.addEventListener('click', event => {
        const button = event.target.closest?.('[data-filter-clear]');
        if (button) manager.clearFilters(button.dataset.filterList);
    });

    if (document.readyState === 'loading') {
        document.addEventListener('DOMContentLoaded', init);
    } else {
        init();
    }

    document.addEventListener('htmx:afterSwap', init);
})();
