(function() {
    'use strict';

    // Prevent double-initialization
    if (window.FormsetManager) return;

    const formsetSelector = '[data-formset-container]';
    const rowSelector = '[data-formset-form]';

    class FormsetManagerClass {
        constructor() {
            this.formsets = {};
            this.initialized = new WeakSet();
        }

        /**
         * Initialize all formset containers on the page.
         * Call this after adding new content via AJAX/HTMX.
         */
        init() {
            document.querySelectorAll(formsetSelector).forEach(container => {
                if (!this.initialized.has(container)) {
                    this.registerFormset(container);
                    this.initialized.add(container);
                }
            });

            // Bind add buttons
            document.querySelectorAll('[data-formset-add]').forEach(btn => {
                if (!this.initialized.has(btn)) {
                    this.bindAddButton(btn);
                    this.initialized.add(btn);
                }
            });

            // Bind remove buttons (including ones in existing forms)
            document.querySelectorAll('[data-formset-remove]').forEach(btn => {
                if (!this.initialized.has(btn)) {
                    this.bindRemoveButton(btn);
                    this.initialized.add(btn);
                }
            });
        }

        /**
         * Register a formset container for management.
         */
        registerFormset(container) {
            const prefix = container.dataset.formsetPrefix;
            if (!prefix) {
                console.error('FormsetManager: Container missing data-formset-prefix');
                return;
            }

            const emptyFormId = container.dataset.formsetEmptyForm || `empty_${prefix}_form`;
            const emptyFormEl = document.getElementById(emptyFormId);

            if (!emptyFormEl) {
                console.error(`FormsetManager: Empty form template not found: #${emptyFormId}`);
                return;
            }

            const escapedPrefix = prefix.replace(/[.*+?^${}()|[\]\\]/g, '\\$&');
            this.formsets[prefix] = {
                container: container,
                emptyForm: emptyFormEl,
                animate: container.dataset.formsetAnimate === 'true',
                indexPattern: new RegExp(String.raw`^((?:id_)?${escapedPrefix}-)(\d+)(?=-|$)`)
            };
        }

        /**
         * Bind click handler to an add button.
         */
        bindAddButton(btn) {
            const prefix = btn.dataset.formsetAdd;
            btn.addEventListener('click', (e) => {
                e.preventDefault();
                this.addForm(prefix);
            });
        }

        /**
         * Bind click handler to a remove button.
         */
        bindRemoveButton(btn) {
            const prefix = btn.dataset.formsetRemove;
            btn.addEventListener('click', (e) => {
                e.preventDefault();
                this.removeForm(btn, prefix);
            });
        }

        /**
         * Add a new form to the formset.
         */
        addForm(prefix) {
            const totalFormsInput = document.getElementById(`id_${prefix}-TOTAL_FORMS`);
            if (!totalFormsInput) {
                console.error(`FormsetManager: TOTAL_FORMS input not found for prefix: ${prefix}`);
                return;
            }

            const formsetInfo = this.formsets[prefix];
            if (!formsetInfo) {
                console.error(`FormsetManager: Formset not registered for prefix: ${prefix}`);
                return;
            }

            const currentCount = parseInt(totalFormsInput.value, 10);
            const newIndex = currentCount;

            // Clone the empty form template HTML and replace __prefix__ placeholders
            let newFormHtml = formsetInfo.emptyForm.innerHTML;
            newFormHtml = newFormHtml.replace(/__prefix__/g, newIndex);

            // Create wrapper div and insert
            const wrapper = document.createElement('div');
            wrapper.innerHTML = newFormHtml;
            const newFormEl = wrapper.firstElementChild || wrapper;
            if (!newFormEl.matches(rowSelector)) {
                console.error('FormsetManager: Empty form needs a data-formset-form row');
                return;
            }

            // Apply animation if enabled
            if (formsetInfo.animate) {
                newFormEl.style.opacity = '0';
                newFormEl.style.transform = 'translateY(-10px)';
            }

            formsetInfo.container.appendChild(newFormEl);

            // Update TOTAL_FORMS
            totalFormsInput.value = newIndex + 1;

            // Animate in
            if (formsetInfo.animate) {
                requestAnimationFrame(() => {
                    newFormEl.style.transition = 'opacity 0.2s ease, transform 0.2s ease';
                    newFormEl.style.opacity = '1';
                    newFormEl.style.transform = 'translateY(0)';
                });
            }

            // Re-initialize widgets
            this.reinitializeWidgets(newFormEl);

            // Re-bind remove buttons in the new form
            newFormEl.querySelectorAll('[data-formset-remove]').forEach(btn => {
                if (!this.initialized.has(btn)) {
                    this.bindRemoveButton(btn);
                    this.initialized.add(btn);
                }
            });

            // Dispatch custom event for extensibility
            const event = new CustomEvent('formset:added', {
                bubbles: true,
                detail: { prefix, index: newIndex, form: newFormEl }
            });
            formsetInfo.container.dispatchEvent(event);

            return newFormEl;
        }

        /**
         * Remove a form from the formset.
         * A DELETE checkbox keeps the row in the post. Extras without one are removed.
         */
        removeForm(removeBtn, prefix) {
            const formset = this.formsets[prefix];
            const formRow = removeBtn.closest(rowSelector);
            const container = formset?.container;
            if (!container || !formRow || formRow === container
                || removeBtn.closest(formsetSelector) !== container
                || formRow.closest(formsetSelector) !== container) {
                console.error('FormsetManager: Remove button needs a marked row in its formset');
                return;
            }

            const index = this.rowIndex(formRow, formset.indexPattern);
            const initialCount = this.initialFormCount(prefix);
            if (index === null || initialCount === null) {
                console.error('FormsetManager: Could not determine the form row index');
                return;
            }
            const deleteCheckbox = Array.from(formRow.querySelectorAll('input[type="checkbox"]'))
                .find(input => input.name === `${prefix}-${index}-DELETE`
                    && input.closest(rowSelector) === formRow);
            const notifyRemoval = deleted => document.dispatchEvent(new CustomEvent('formset:removed', {
                bubbles: true,
                detail: { prefix, form: formRow, deleted }
            }));

            if (deleteCheckbox) {
                // Mark for deletion and hide
                deleteCheckbox.checked = true;
                if (formset.animate) {
                    formRow.style.transition = 'opacity 0.2s ease, max-height 0.2s ease';
                    formRow.style.opacity = '0';
                    formRow.style.maxHeight = '0';
                    formRow.style.overflow = 'hidden';
                    setTimeout(() => {
                        formRow.style.display = 'none';
                    }, 200);
                } else {
                    formRow.style.display = 'none';
                }
                notifyRemoval(true);
                return;
            }

            if (index < initialCount) {
                console.error('FormsetManager: Initial form needs its DELETE checkbox');
                return;
            }

            const remove = () => {
                if (this.reindexForms(prefix, formRow)) notifyRemoval(false);
            };
            if (formset.animate) {
                formRow.style.transition = 'opacity 0.2s ease, transform 0.2s ease';
                formRow.style.opacity = '0';
                formRow.style.transform = 'translateY(-10px)';
                setTimeout(remove, 200);
            } else {
                remove();
            }
        }

        initialFormCount(prefix) {
            const input = document.getElementById(`id_${prefix}-INITIAL_FORMS`);
            const count = input?.value ? Number(input.value) : NaN;
            return Number.isSafeInteger(count) && count >= 0 ? count : null;
        }

        rowIndex(row, pattern) {
            for (const field of row.querySelectorAll('[name]')) {
                const match = field.getAttribute('name').match(pattern);
                if (match && field.closest(rowSelector) === row) return Number(match[2]);
            }
            return null;
        }

        /**
         * Remove an extra and compact extra indices while keeping initial slots stable.
         */
        reindexForms(prefix, removedRow) {
            const formset = this.formsets[prefix];
            const totalForms = document.getElementById(`id_${prefix}-TOTAL_FORMS`);
            const initialCount = this.initialFormCount(prefix);
            if (!formset?.container.isConnected || !totalForms || initialCount === null) return false;

            const { container, indexPattern } = formset;
            const rows = Array.from(container.querySelectorAll(rowSelector))
                .filter(row => row.closest(formsetSelector) === container)
                .map(row => ({ row, index: this.rowIndex(row, indexPattern) }));
            if (rows.some(({ index }) => index === null)) {
                console.error('FormsetManager: Cannot compact unindexed form rows');
                return false;
            }

            const extras = rows.filter(({ index }) => index >= initialCount);
            if (removedRow && !extras.some(({ row }) => row === removedRow)) return false;
            removedRow?.remove();

            const remaining = extras.filter(({ row }) => row !== removedRow);
            remaining.forEach(({ row, index }, offset) => {
                const newIndex = initialCount + offset;
                if (newIndex === index) return;
                const renumber = (match, start, oldIndex) =>
                    Number(oldIndex) === index ? `${start}${newIndex}` : match;
                const elements = row.querySelectorAll('[name], [id], label[for], [data-prefix]');
                for (const element of [row, ...elements]) {
                    for (const attribute of ['name', 'id', 'for', 'data-prefix']) {
                        const value = element.getAttribute(attribute);
                        if (value === null) continue;
                        const updated = value.replace(indexPattern, renumber);
                        if (updated !== value) element.setAttribute(attribute, updated);
                    }
                }
            });
            totalForms.value = initialCount + remaining.length;
            return true;
        }

        /**
         * Re-initialize dependent widgets after adding a new form.
         */
        reinitializeWidgets(formEl) {
            // Re-initialize ChainedSelect if available
            if (window.ChainedSelect) {
                window.ChainedSelect.init();
            }

            // Re-initialize any other widgets that may be present
            // ConditionalFields, DatePicker, etc.
            if (window.ConditionalFields) {
                window.ConditionalFields.init();
            }

            // Trigger a custom event for any other widget initialization
            const event = new CustomEvent('formset:widgetsInit', {
                bubbles: true,
                detail: { form: formEl }
            });
            formEl.dispatchEvent(event);
        }

        /**
         * Get the current form count for a formset.
         */
        getFormCount(prefix) {
            const totalFormsInput = document.getElementById(`id_${prefix}-TOTAL_FORMS`);
            return totalFormsInput ? parseInt(totalFormsInput.value, 10) : 0;
        }

        /**
         * Programmatically add multiple forms.
         */
        addForms(prefix, count) {
            const forms = [];
            for (let i = 0; i < count; i++) {
                forms.push(this.addForm(prefix));
            }
            return forms;
        }
    }

    window.FormsetManager = new FormsetManagerClass();

    const init = () => window.FormsetManager.init();

    if (document.readyState === 'loading') {
        document.addEventListener('DOMContentLoaded', init);
    } else {
        init();
    }

    // Re-initialize after htmx swaps.
    document.addEventListener('htmx:afterSwap', init);
})();
