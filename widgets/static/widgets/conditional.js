(function() {
    'use strict';

    if (window.ConditionalFields) return;

    class ConditionalFieldsManager {
        constructor() {
            this.ruleSets = new WeakMap();
            this.watchedFields = new WeakSet();
        }

        init() {
            this.applyAllRules();
        }

        ruleSetFor(script) {
            if (this.ruleSets.has(script)) return this.ruleSets.get(script);

            let ruleSet = null;
            try {
                const data = JSON.parse(script.textContent);
                ruleSet = {
                    script,
                    rules: data.rules || {},
                    context: data.context || {},
                    sourceIds: data.source_ids || {},
                    wrapperIds: data.wrapper_ids || {},
                    originalPrefix: data.prefix
                };
            } catch (error) {
                console.error('ConditionalFields: Failed to parse rules:', error);
            }
            this.ruleSets.set(script, ruleSet);
            return ruleSet;
        }

        elementFor(ruleSet, id) {
            if (!id) return null;
            id = String(id);

            // Compaction updates the script's data-prefix along with the row's HTML ids.
            const prefix = ruleSet.script.dataset.prefix;
            const original = ruleSet.originalPrefix;
            const start = id === `id_${original}` || id.startsWith(`id_${original}-`) ? 'id_' : '';
            const oldPrefix = `${start}${original}`;
            const standardId = id === oldPrefix || id.startsWith(`${oldPrefix}-`);
            const currentId = prefix && original && prefix !== original && standardId
                ? `${start}${prefix}${id.slice(oldPrefix.length)}`
                : id;
            const row = ruleSet.script.closest('[data-formset-form]');
            if (!row) return document.getElementById(currentId);

            // A custom id may have kept its original value during compaction.
            const find = value => row.id === value ? row : row.querySelector(`#${CSS.escape(value)}`);
            return find(currentId) || (currentId !== id ? find(id) : null);
        }

        setupListeners(ruleSet) {
            for (const id of Object.values(ruleSet.sourceIds)) {
                const field = this.elementFor(ruleSet, id);
                if (!field || this.watchedFields.has(field)) continue;
                this.watchedFields.add(field);

                const update = () => this.applyAllRules();
                field.addEventListener('change', update);
                field.addEventListener('metadata:change', update);
            }
        }

        applyAllRules() {
            for (const script of document.querySelectorAll('script[data-conditional-rules]')) {
                const ruleSet = this.ruleSetFor(script);
                if (!ruleSet) continue;
                this.setupListeners(ruleSet);
                for (const [targetField, config] of Object.entries(ruleSet.rules)) {
                    this.applyRule(ruleSet, targetField, config);
                }
            }
        }

        applyRule(ruleSet, targetField, config) {
            const wrapper = this.elementFor(ruleSet, ruleSet.wrapperIds[targetField]);
            if (!wrapper) return;

            let visible = true;

            // Check visible_when conditions (all must be true)
            if (config.visible_when) {
                visible = this.checkConditions(ruleSet, config.visible_when, true);
            }

            // Check hidden_when conditions (if any is true, hide)
            if (config.hidden_when && visible) {
                visible = !this.checkConditions(ruleSet, config.hidden_when, false);
            }

            wrapper.classList.toggle('d-none', !visible);
        }

        checkConditions(ruleSet, conditions, requireAll) {
            const results = [];

            for (const [sourceField, checks] of Object.entries(conditions)) {
                if (sourceField === '_context') {
                    // Check context variables
                    for (const [contextVar, expectedValue] of Object.entries(checks)) {
                        results.push(ruleSet.context[contextVar] === expectedValue);
                    }
                    continue;
                }

                const field = this.elementFor(ruleSet, ruleSet.sourceIds[sourceField]);
                if (!field) {
                    results.push(false);
                    continue;
                }

                // Handle checkbox inputs
                const isCheckbox = field.type === 'checkbox';
                const value = isCheckbox ? field.checked : field.value;

                // Check checked_is (for checkboxes)
                if (checks.checked_is !== undefined) {
                    results.push(field.checked === checks.checked_is);
                    continue;  // Skip other checks for checkbox
                }

                // Check value_is
                if (checks.value_is !== undefined) {
                    results.push(value === checks.value_is);
                }

                // Check value_in
                if (checks.value_in !== undefined) {
                    results.push(checks.value_in.includes(value));
                }

                // Check value_not_in
                if (checks.value_not_in !== undefined) {
                    results.push(!checks.value_not_in.includes(value));
                }

                // Check metadata_is
                if (checks.metadata_is !== undefined) {
                    const metadata = this.getMetadata(field);
                    for (const [key, expected] of Object.entries(checks.metadata_is)) {
                        results.push(metadata[key] === expected);
                    }
                }

                // Check metadata_truthy
                if (checks.metadata_truthy !== undefined) {
                    const metadata = this.getMetadata(field);
                    const val = metadata[checks.metadata_truthy];
                    results.push(val === 'true' || val === 'True' || val === true);
                }
            }

            if (results.length === 0) return true;

            if (requireAll) {
                return results.every(r => r);
            } else {
                return results.some(r => r);
            }
        }

        getMetadata(field) {
            if (window.OptionMetadata) {
                return window.OptionMetadata.get(field);
            }
            // Fallback: read from selected option directly
            if (field.selectedOptions && field.selectedOptions.length > 0) {
                const option = field.selectedOptions[0];
                const metadata = {};
                for (const key in option.dataset) {
                    metadata[key] = option.dataset[key];
                }
                return metadata;
            }
            return {};
        }
    }

    window.ConditionalFields = new ConditionalFieldsManager();

    const init = () => window.ConditionalFields.init();

    if (document.readyState === 'loading') {
        document.addEventListener('DOMContentLoaded', init);
    } else {
        init();
    }

    // Re-initialize after htmx swaps.
    document.addEventListener('htmx:afterSwap', init);
})();
