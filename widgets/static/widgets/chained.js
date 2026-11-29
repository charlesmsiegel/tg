(function() {
    'use strict';

    if (window.ChainedSelect) return;

    // Legacy formsets can put their empty Django form in a hidden div.
    const selectSelector = 'select[data-chained-select][data-chain-name]:not([name*="-__prefix__-"])';

    class ChainedSelectManager {
        constructor() {
            this.initialized = new WeakSet();
            this.requests = new WeakMap();
            this.choiceTrees = new WeakMap();
        }

        init() {
            this.choiceTrees = new WeakMap();
            for (const select of document.querySelectorAll(selectSelector)) {
                if (!select.dataset.chainName || this.initialized.has(select)) continue;
                this.initialized.add(select);
                select.addEventListener('change', () => this.handleChange(select));
            }
        }

        scopeFor(select) {
            return select.closest('[data-formset-form], form') || document;
        }

        chainControls(select) {
            const scope = this.scopeFor(select);
            const chainName = select.dataset.chainName;
            const prefix = this.prefixFor(select);
            // FormsetManager compacts HTML names without replacing surviving rows.
            return Array.from(scope.querySelectorAll(selectSelector))
                .filter(control => control.dataset.chainName === chainName
                    && this.scopeFor(control) === scope && this.prefixFor(control) === prefix)
                .sort((a, b) => a.dataset.chainPosition - b.dataset.chainPosition);
        }

        prefixFor(select) {
            const name = select.name || select.id;
            return name.slice(0, name.lastIndexOf('-') + 1);
        }

        getFieldName(select) {
            const name = select.name || select.id;
            return name.slice(name.lastIndexOf('-') + 1);
        }

        treeFor(root) {
            // ChainedSelect.render places the tree immediately after its root.
            const script = root.nextElementSibling;
            const chainName = root.dataset.chainName;
            if (!script?.matches('script[data-chain-tree]') || script.dataset.chainTree !== chainName) {
                return null;
            }
            if (!this.choiceTrees.has(script)) {
                let tree = null;
                try {
                    tree = JSON.parse(script.textContent);
                } catch (error) {
                    console.error(`ChainedSelect: Failed to parse tree for ${chainName}:`, error);
                }
                this.choiceTrees.set(script, tree);
            }
            return this.choiceTrees.get(script);
        }

        childrenAfter(parent, controls) {
            return controls.filter(control =>
                Number(control.dataset.chainPosition) > Number(parent.dataset.chainPosition)
            );
        }

        handleChange(parent) {
            if (!parent.isConnected) return;
            const controls = this.chainControls(parent);
            const children = this.childrenAfter(parent, controls);
            if (children.length === 0) return;

            this.updateChildSelect(parent, children[0], controls);
            children.slice(1).forEach(child => this.resetSelect(child));
        }

        async updateChildSelect(parent, select, controls) {
            const parentValue = parent.value;
            const ajaxUrl = select.dataset.ajaxUrl;
            const emptyLabel = select.dataset.emptyLabel || '---------';
            if (!ajaxUrl) {
                const tree = this.treeFor(controls[0]);
                if (!tree) {
                    this.resetSelect(select);
                    return;
                }
                const key = `${this.getFieldName(parent)}:${parentValue}`;
                if (this.requests.delete(select)) select.disabled = false;
                this.setOptions(select, emptyLabel, tree[key] || []);
                select.dispatchEvent(new Event('change', { bubbles: true }));
                return;
            }

            if (!parentValue) {
                this.resetSelect(select);
                return;
            }

            const request = {};
            this.requests.set(select, request);
            select.disabled = true;
            this.setOptions(select, 'Loading...', []);

            const canApplyResponse = () => {
                if (this.requests.get(select) !== request) return false;
                if (select.isConnected && parent.isConnected && parent.value === parentValue
                    && this.childrenAfter(parent, this.chainControls(parent))[0] === select) return true;
                this.resetSelect(select);
                return false;
            };

            try {
                const url = new URL(ajaxUrl, window.location.origin);
                url.searchParams.set('field', this.getFieldName(select));
                url.searchParams.set('parent_value', parentValue);

                const formPath = select.dataset.formPath
                    || controls.find(control => control.dataset.formPath)?.dataset.formPath;
                if (formPath) url.searchParams.set('form', formPath);

                const response = await fetch(url, {
                    headers: { 'X-Requested-With': 'XMLHttpRequest' }
                });

                const data = await response.json().catch(error => {
                    if (response.ok) throw error;
                    return {};
                });
                if (!canApplyResponse()) return;
                if (!response.ok || data.error) throw new Error(data.error || `HTTP ${response.status}`);
                this.setOptions(select, emptyLabel, data.choices || []);
                select.disabled = false;
                select.dispatchEvent(new Event('change', { bubbles: true }));
            } catch (error) {
                if (!canApplyResponse()) return;
                console.error('ChainedSelect error:', error);
                this.setOptions(select, 'Error loading', []);
                select.disabled = false;
            } finally {
                if (this.requests.get(select) === request) this.requests.delete(select);
            }
        }

        resetSelect(select) {
            this.requests.delete(select);
            this.setOptions(select, select.dataset.emptyLabel || '---------', []);
            select.disabled = false;
            select.value = '';
        }

        setOptions(select, emptyLabel, choices) {
            select.innerHTML = '';
            const emptyOpt = document.createElement('option');
            emptyOpt.value = '';
            emptyOpt.textContent = emptyLabel;
            select.appendChild(emptyOpt);

            choices.forEach(choice => {
                const option = document.createElement('option');
                option.value = choice.value;
                option.textContent = choice.label;
                // Add metadata as data attributes if present
                if (choice.metadata) {
                    for (const key in choice.metadata) {
                        option.dataset[key] = choice.metadata[key];
                    }
                }
                select.appendChild(option);
            });

            // Fire metadata:change event if OptionMetadata is available
            if (window.OptionMetadata && select.value) {
                window.OptionMetadata.fireMetadataChange(select);
            }
        }

        chainByName(chainName) {
            const matches = document.querySelectorAll(
                `${selectSelector}[data-chain-name="${CSS.escape(chainName)}"]`
            );
            const last = matches[matches.length - 1];
            return last ? this.chainControls(last) : [];
        }

        setValue(chainName, fieldName, value) {
            const select = this.chainByName(chainName).find(item => this.getFieldName(item) === fieldName);
            if (!select) return;
            select.value = value;
            this.handleChange(select);
        }

        getValues(chainName) {
            return Object.fromEntries(
                this.chainByName(chainName).map(select => [this.getFieldName(select), select.value])
            );
        }
    }

    window.ChainedSelect = new ChainedSelectManager();

    const init = () => window.ChainedSelect.init();

    if (document.readyState === 'loading') {
        document.addEventListener('DOMContentLoaded', init);
    } else {
        init();
    }

    // Re-initialize after htmx swaps.
    document.addEventListener('htmx:afterSwap', init);
})();
