"""Real Chromium characterization tests, with no database or driver download.

Run with ``python -m widgets.tests.test_static_assets_browser`` or Django's
test runner. Set TG_BROWSER_BINARY when Chrome/Chromium is not on PATH or in
its standard Windows location. Missing browsers skip; browser failures fail.
"""

import html
import json
import os
import re
import shutil
import subprocess
import tempfile
import threading
import unittest
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

import django
from django import forms
from django.conf import settings
from django.contrib.staticfiles import finders
from django.core.signals import request_finished
from django.template import Context, Template
from django.template.loader import render_to_string
from django.test import SimpleTestCase
from django.urls import reverse

from widgets import ChainedChoiceField, ChainedSelectMixin
from widgets.mixins.conditional import ConditionalFieldsMixin
from widgets.widgets.chained import ChainedSelect
from widgets.widgets.create_or_select import CreateOrSelectWidget
from widgets.widgets.filterable import filterable_list_script_tag
from widgets.widgets.formset_manager import formset_manager_script_tag
from widgets.widgets.metadata_select import OptionMetadataSelect

ROOT = Path(__file__).resolve().parents[2]


class ConditionalNoteForm(ConditionalFieldsMixin, forms.Form):
    category = forms.ChoiceField(choices=[("other", "Other"), ("note", "Note")])
    note = forms.CharField(required=False)
    conditional_fields = {"note": {"visible_when": {"category": {"value_is": "note"}}}}


def render_conditional_note(form):
    return (
        str(form["category"])
        + f'<div class="tl-field d-none" id="{form["note"].html_name}_wrap">{form["note"]}</div>'
        + form.conditional_js()
    )


def render_conditional_note_formset(formset):
    return Template(
        """
        {% load formset_tags widget_media %}
        <form>
          {% formset formset %}
            {{ subform.category }}
            <div id="{{ subform.note.html_name }}_wrap" class="tl-field d-none">
              {{ subform.note }}
            </div>
            {% if subform.exact %}
              <div id="{{ subform.prefix }}" class="tl-field d-none">{{ subform.exact }}</div>
            {% endif %}
            {{ subform.conditional_js }}
          {% endformset %}
        </form>
        {% page_media %}
        """
    ).render(Context({"formset": formset}))


class StaticAssetsBrowserTests(SimpleTestCase):
    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        candidates = [
            os.environ.get("TG_BROWSER_BINARY"),
            shutil.which("chromium"),
            shutil.which("chromium-browser"),
            shutil.which("google-chrome"),
            "C:/Program Files/Google/Chrome/Application/chrome.exe",
            "C:/Program Files (x86)/Microsoft/Edge/Application/msedge.exe",
        ]
        cls.browser = next((p for p in candidates if p and Path(p).is_file()), None)
        if not cls.browser:
            raise unittest.SkipTest("Set TG_BROWSER_BINARY to a local Chromium browser")

    def setUp(self):
        # The original inline implementation resets per-request emission flags.
        request_finished.send(sender=self.__class__)

    def run_browser(self, body, assertions, media=""):
        harness = """
        <script>
        window.addEventListener('load', async () => {
            const result = document.createElement('pre');
            result.id = 'browser-test-result';
            const check = (value, message) => { if (!value) throw Error(message); };
            const get = id => document.getElementById(id);
            const change = (id, value) => {
                get(id).value = value;
                get(id).dispatchEvent(new Event('change', {bubbles:true}));
                get(id).dispatchEvent(new Event('input', {bubbles:true}));
            };
            const visible = id => getComputedStyle(get(id)).display !== 'none';
            try {
                ASSERTIONS
                result.textContent = JSON.stringify({passed: true});
            } catch (error) {
                result.textContent = JSON.stringify({passed: false, error: error.stack});
            }
            document.body.appendChild(result);
        });
        </script>
        """.replace(
            "ASSERTIONS", assertions
        )
        page = (
            '<!doctype html><html><head><meta charset="utf-8">'
            "<style>.d-none {display:none}</style>"
            + str(media)
            + "</head><body>"
            + str(body)
            + harness
            + "</body></html>"
        ).encode()
        missing = []

        class Handler(BaseHTTPRequestHandler):
            def do_GET(self):
                if self.path == "/":
                    content, mime = page, "text/html; charset=utf-8"
                elif self.path.startswith(settings.STATIC_URL):
                    asset = finders.find(self.path.removeprefix(settings.STATIC_URL))
                    if not asset:
                        missing.append(self.path)
                        self.send_error(404)
                        return
                    content, mime = Path(asset).read_bytes(), "text/javascript"
                else:
                    self.send_error(404)
                    return
                self.send_response(200)
                self.send_header("Content-Type", mime)
                self.end_headers()
                self.wfile.write(content)

            def log_message(self, *args):
                pass

        server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()
        try:
            with tempfile.TemporaryDirectory(prefix="tg-browser-") as profile:
                completed = subprocess.run(
                    [
                        self.browser,
                        "--headless=new",
                        "--no-sandbox",
                        "--disable-gpu",
                        "--no-first-run",
                        "--disable-background-networking",
                        f"--user-data-dir={profile}",
                        "--dump-dom",
                        "--virtual-time-budget=1500",
                        f"http://127.0.0.1:{server.server_port}/",
                    ],
                    capture_output=True,
                    text=True,
                    encoding="utf-8",
                    errors="replace",
                    timeout=30,
                )
        finally:
            server.shutdown()
            server.server_close()
            thread.join()
        self.assertFalse(missing, f"Missing static assets: {missing}")
        match = re.search(r'<pre id="browser-test-result">(.*?)</pre>', completed.stdout, re.S)
        self.assertIsNotNone(match, completed.stderr[-3000:] + completed.stdout[-3000:])
        result = json.loads(html.unescape(match.group(1)))
        self.assertTrue(result["passed"], result.get("error"))

    def test_chained_select_populates_and_clears(self):
        root = ChainedSelect(
            chain_name="chain",
            choices=[("", "Choose"), ("a", "A"), ("b", "B")],
            choices_tree={
                "parent:a": [{"value": "one", "label": "One"}],
                "parent:b": [{"value": "two", "label": "Two"}],
            },
        )
        child = ChainedSelect(chain_name="chain", chain_position=1, parent_field="parent")
        self.run_browser(
            root.render("parent", "", {"id": "parent"})
            + child.render("child", "", {"id": "child"}),
            """
            change('parent', 'a');
            check(get('child').options.length === 2, 'populated child');
            check(get('child').options[1].text === 'One', 'first parent choices');
            change('child', 'one');
            change('parent', 'b');
            check(get('child').value === '', 'old selection cleared');
            check(get('child').options[1].value === 'two', 'second parent choices');
            change('parent', '');
            check(get('child').options.length === 1, 'empty parent clears children');
            """,
            root.media + child.media,
        )

    def test_form_choice_map_updates_child_on_change(self):
        class GameForm(ChainedSelectMixin, forms.Form):
            gameline = ChainedChoiceField(choices=[("vtm", "Vampire"), ("mta", "Mage")])
            char_type = ChainedChoiceField(
                parent_field="gameline",
                choices_map={"vtm": [("vampire", "Vampire")], "mta": [("mage", "Mage")]},
            )

        form = GameForm()
        self.run_browser(
            str(form["gameline"]) + str(form["char_type"]),
            """
            change('id_gameline', 'vtm');
            check(get('id_char_type').options[1]?.value === 'vampire', 'VTM types');
            change('id_gameline', 'mta');
            check(get('id_char_type').options[1]?.value === 'mage', 'Mage types');
            """,
            form.media,
        )

    def test_conditional_fields_change_visibility(self):
        form = ConditionalNoteForm()
        self.run_browser(
            render_conditional_note(form),
            """
            check(!visible('note_wrap'), 'initially hidden');
            change('id_category', 'note');
            check(visible('note_wrap'), 'shown after matching value');
            change('id_category', 'other');
            check(!visible('note_wrap'), 'hidden after nonmatching value');
            """,
            form.media,
        )

    def test_conditional_rules_keep_prefixed_forms_independent(self):
        left = ConditionalNoteForm(prefix="left", initial={"category": "note"})
        right = ConditionalNoteForm(prefix="right")
        self.assertTrue(left.visibility["note"])
        self.assertFalse(right.visibility["note"])

        self.run_browser(
            f"<form>{render_conditional_note(left)}</form>"
            f"<form>{render_conditional_note(right)}</form>",
            """
            check(visible('left-note_wrap'), 'left starts visible like its server visibility');
            check(!visible('right-note_wrap'), 'right starts hidden like its server visibility');
            change('id_right-category', 'note');
            check(visible('right-note_wrap') && visible('left-note_wrap'), 'right changes alone');
            change('id_left-category', 'other');
            check(!visible('left-note_wrap') && visible('right-note_wrap'), 'left changes alone');
            """,
            left.media,
        )

    def test_conditional_rules_activate_in_an_htmx_fragment(self):
        form = ConditionalNoteForm(initial={"category": "note"})
        self.run_browser(
            f'<div id="target"></div><template id="partial">{render_conditional_note(form)}</template>',
            """
            check(!get('note_wrap'), 'rules and controls start outside the document');
            const target = get('target');
            target.appendChild(get('partial').content.cloneNode(true));
            target.dispatchEvent(new Event('htmx:afterSwap', {bubbles: true}));
            check(visible('note_wrap'), 'fragment rules apply immediately');
            change('id_category', 'other');
            check(!visible('note_wrap'), 'fragment control changes remain live');
            """,
            form.media,
        )

    def test_conditional_formset_rows_activate_on_add_and_after_compaction(self):
        class RowForm(ConditionalNoteForm):
            late = forms.CharField(required=False)
            exact = forms.CharField(required=False)
            conditional_fields = {
                **ConditionalNoteForm.conditional_fields,
                "late": {"visible_when": {"category": {"value_is": "note"}}},
            }

            def get_conditional_rules(self):
                rules = super().get_conditional_rules()
                rules["exact"] = {**rules["note"], "wrapper_id": self.prefix}
                return rules

        formset = forms.formset_factory(RowForm, extra=0)(prefix="notes")
        self.run_browser(
            render_conditional_note_formset(formset),
            """
            const add = document.querySelector('[data-formset-add="notes"]');
            add.click();
            add.click();
            change('id_notes-1-category', 'note');
            check(visible('notes-1-note_wrap'), 'added row responds to its own control');
            check(visible('notes-1'), 'wrapper with the exact original prefix is visible');
            check(!visible('notes-0-note_wrap'), 'sibling row stays hidden');
            const firstRow = get('id_notes-0-category').closest('[data-formset-form]');
            firstRow.querySelector('[data-formset-remove]').click();
            check(visible('notes-0-note_wrap'), 'compaction retains surviving row visibility');
            check(!get('notes-0-late_wrap') && !get('notes-1-late_wrap'), 'late wrapper never rendered');
            const remainingRow = get('id_notes-0-category').closest('[data-formset-form]');
            remainingRow.insertAdjacentHTML(
                'beforeend', '<div id="notes-0-late_wrap" class="tl-field d-none">Late</div>'
            );
            get('notes-0-late_wrap').dispatchEvent(new Event('htmx:afterSwap', {bubbles: true}));
            check(visible('notes-0-late_wrap'), 'late wrapper follows the compacted row');
            change('id_notes-0-category', 'other');
            check(!visible('notes-0-note_wrap'), 'compacted control still drives its own wrapper');
            check(!visible('notes-0-late_wrap'), 'late wrapper follows subsequent changes');
            check(!visible('notes-0'), 'wrapper with the exact live prefix follows the control');
            """,
        )

    def test_conditional_formset_custom_ids_keep_reused_row_slots_independent(self):
        formset = forms.formset_factory(ConditionalNoteForm, extra=0)(
            prefix="notes", auto_id="control_%s"
        )
        # FormsetManager finds the management inputs by their standard IDs.
        formset.management_form.auto_id = "id_%s"
        self.run_browser(
            render_conditional_note_formset(formset),
            """
            const category = name => document.querySelector('[name="' + name + '"]');
            const add = document.querySelector('[data-formset-add="notes"]');
            add.click();
            add.click();
            category('notes-0-category').closest('[data-formset-form]')
                .querySelector('[data-formset-remove]').click();
            const survivor = category('notes-0-category');
            // A different control in the same row can use the vacated ID.
            survivor.closest('[data-formset-form]').insertAdjacentHTML(
                'beforeend', '<input id="control_notes-0-category">'
            );
            survivor.value = 'note';
            survivor.dispatchEvent(new Event('change', {bubbles: true}));
            check(visible('notes-0-note_wrap'), 'surviving custom ID still drives its wrapper');
            survivor.value = 'other';
            survivor.dispatchEvent(new Event('change', {bubbles: true}));
            add.click();
            const newcomer = category('notes-1-category');
            check(newcomer.id.startsWith('control_'), 'new row uses Django custom IDs');
            newcomer.value = 'note';
            newcomer.dispatchEvent(new Event('change', {bubbles: true}));
            check(visible('notes-1-note_wrap'), 'new row shows its own dependent field');
            check(!visible('notes-0-note_wrap'), 'surviving row stays hidden');
            """,
        )

    def test_create_or_select_toggle(self):
        widget = CreateOrSelectWidget(group_name="item")
        self.run_browser(
            """
            <div id="existing" data-create-or-select-container="item" data-create-or-select-mode="select">Existing</div>
            <div id="new" data-create-or-select-container="item" data-create-or-select-mode="create">New</div>
            """
            + widget.render("create", False, {"id": "create"}),
            """
            check(visible('existing') && !visible('new'), 'initial select mode');
            get('create').click();
            check(!visible('existing') && visible('new'), 'create mode');
            get('create').click();
            check(visible('existing') && !visible('new'), 'return to select');
            """,
            widget.media,
        )

    def test_option_metadata_change_event(self):
        widget = OptionMetadataSelect(
            choices=[("a", "A", {"cost": "2"}), ("b", "B", {"cost": "5"})]
        )
        self.run_browser(
            widget.render("choice", "a", {"id": "choice"}),
            """
            check(OptionMetadata.get('#choice').cost === '2', 'initial metadata');
            let detail;
            get('choice').addEventListener('metadata:change', event => detail = event.detail);
            change('choice', 'b');
            check(detail.value === 'b' && detail.metadata.cost === '5', 'metadata event');
            """,
            widget.media,
        )

    def test_formset_add_remove_and_delete(self):
        self.run_browser(
            """
            <input id="id_items-INITIAL_FORMS" value="1">
            <input id="id_items-TOTAL_FORMS" value="1">
            <div data-formset-container data-formset-prefix="items" id="rows">
              <div data-formset-form id="existing"><input name="items-0-title">
                <input type="checkbox" name="items-0-DELETE" id="deleted">
                <button id="delete" data-formset-remove="items">Remove</button></div>
            </div>
            <template id="empty_items_form"><div data-formset-form>
              <input name="items-__prefix__-title" id="id_items-__prefix__-title">
              <button data-formset-remove="items">Remove</button></div></template>
            <button id="add" data-formset-add="items">Add</button>
            """
            + formset_manager_script_tag(),
            """
            const events = [];
            document.addEventListener('formset:added', event => {
                events.push('added:' + event.detail.prefix + ':' + event.detail.index);
            });
            document.addEventListener('formset:removed', event => {
                events.push('removed:' + event.detail.prefix + ':' + event.detail.deleted);
            });
            get('add').click();
            get('add').click();
            check(get('id_items-TOTAL_FORMS').value === '3', 'two forms added');
            check(!!get('id_items-2-title'), 'prefix substituted');
            get('rows').children[2].querySelector('button').click();
            check(get('id_items-TOTAL_FORMS').value === '2', 'new form removed');
            check(!!get('id_items-1-title') && !get('id_items-2-title'), 'last row removed');
            get('delete').click();
            check(get('deleted').checked && !visible('existing'), 'existing row marked deleted');
            check(get('id_items-TOTAL_FORMS').value === '2', 'deleted row retained for submission');
            check(events.join() === 'added:items:1,added:items:2,removed:items:false,removed:items:true',
                  'add and remove events describe the changed rows');
            """,
        )

    def test_formset_remove_middle_row_renumbers_the_rest(self):
        """Removing a new row renumbers later rows, so no submitted row is dropped (U12)."""
        self.run_browser(
            """
            <input id="id_items-INITIAL_FORMS" value="1">
            <input id="id_items-TOTAL_FORMS" value="1">
            <div data-formset-container data-formset-prefix="items" id="rows">
              <div data-formset-form id="existing"><input name="items-0-title" value="kept">
                <input type="checkbox" name="items-0-DELETE" id="deleted">
                <button id="delete" data-formset-remove="items">Remove</button></div>
            </div>
            <template id="empty_items_form"><div data-formset-form>
              <label for="id_items-__prefix__-title">Title</label>
              <input name="items-__prefix__-title" id="id_items-__prefix__-title">
              <button data-formset-remove="items">Remove</button></div></template>
            <button id="add" data-formset-add="items">Add</button>
            """
            + formset_manager_script_tag(),
            """
            get('delete').click();
            get('add').click();
            get('add').click();
            get('add').click();
            get('id_items-1-title').value = 'one';
            get('id_items-2-title').value = 'two';
            get('id_items-3-title').value = 'three';
            get('id_items-1-title').parentElement.querySelector('button').click();
            const names = [...document.querySelectorAll('#rows input[name$="-title"]')]
                .map(input => input.name + '=' + input.value);
            check(
                names.join() === 'items-0-title=kept,items-1-title=two,items-2-title=three',
                'rows renumbered: ' + names.join()
            );
            check(get('id_items-TOTAL_FORMS').value === '3', 'deleted row still counted');
            check(!get('id_items-3-title'), 'no stale last index');
            check(
                document.querySelector('label[for="id_items-2-title"]'),
                'label for= renumbered'
            );
            """,
        )

    def test_formset_remove_without_row_marker_leaves_container_intact(self):
        self.run_browser(
            """
            <input id="id_items-INITIAL_FORMS" value="0">
            <input id="id_items-TOTAL_FORMS" value="1">
            <div data-formset-container data-formset-prefix="items" id="rows">
              <div><button id="remove" data-formset-remove="items">Remove</button></div>
              <div data-formset-form id="other"><input name="items-0-title"></div>
            </div>
            <template id="empty_items_form"><div data-formset-form></div></template>
            """
            + formset_manager_script_tag(),
            """
            get('remove').click();
            check(!!get('rows') && !!get('other'), 'unmarked remove leaves the formset intact');
            check(get('id_items-TOTAL_FORMS').value === '1', 'total stays unchanged');
            """,
        )

    def test_formset_nested_button_cannot_remove_outer_row(self):
        self.run_browser(
            """
            <input type="hidden" id="id_outer-INITIAL_FORMS" name="outer-INITIAL_FORMS" value="0">
            <input type="hidden" id="id_outer-TOTAL_FORMS" name="outer-TOTAL_FORMS" value="1">
            <div data-formset-container data-formset-prefix="outer">
              <div id="outer-row" data-formset-form>
                <input id="id_outer-0-title" name="outer-0-title" value="Outer">
                <div data-formset-container data-formset-prefix="inner">
                  <input type="hidden" id="id_inner-INITIAL_FORMS" name="inner-INITIAL_FORMS" value="0">
                  <input type="hidden" id="id_inner-TOTAL_FORMS" name="inner-TOTAL_FORMS" value="1">
                  <div id="inner-row" data-formset-form>
                    <input id="id_inner-0-title" name="inner-0-title" value="Inner">
                  </div>
                  <button id="stale-remove" data-formset-remove="outer">Remove</button>
                </div>
              </div>
            </div>
            <template id="empty_outer_form"><div data-formset-form></div></template>
            <template id="empty_inner_form"><div data-formset-form></div></template>
            """
            + formset_manager_script_tag(),
            """
            get('stale-remove').click();
            check(!!get('outer-row') && !!get('inner-row'), 'nested button leaves both rows intact');
            check(get('id_outer-TOTAL_FORMS').value === '1', 'outer count unchanged');
            check(get('id_inner-TOTAL_FORMS').value === '1', 'inner count unchanged');
            """,
        )

    def test_formset_compacts_interleaved_extras_without_moving_saved_slots(self):
        self.run_browser(
            """
            <form id="form">
              <input type="hidden" id="id_items-INITIAL_FORMS" name="items-INITIAL_FORMS" value="2">
              <input type="hidden" id="id_items-TOTAL_FORMS" name="items-TOTAL_FORMS" value="4">
              <div data-formset-container data-formset-prefix="items" id="rows">
                <div data-formset-form>
                  <input type="hidden" id="id_items-0-id" name="items-0-id" value="10">
                  <input name="items-0-title" value="First saved">
                </div>
                <div data-formset-form id="discard">
                  <input name="items-2-title" value="Removed">
                  <button type="button" id="remove" data-formset-remove="items">Remove</button>
                </div>
                <div data-formset-form id="kept-extra" data-prefix="items-3">
                  <label for="id_items-3-title">Title</label>
                  <input id="id_items-3-title" name="items-3-title" value="Kept extra">
                  <div data-prefix="items-3"></div>
                </div>
                <div data-formset-form>
                  <input type="hidden" id="id_items-1-id" name="items-1-id" value="20">
                  <input name="items-1-title" value="Second saved">
                </div>
              </div>
            </form>
            <template id="empty_items_form"><div data-formset-form></div></template>
            """
            + formset_manager_script_tag(),
            """
            get('remove').click();
            check(!get('discard'), 'selected extra row removed');
            const posted = new FormData(get('form'));
            check(posted.get('items-INITIAL_FORMS') === '2', 'initial row count retained');
            check(posted.get('items-0-id') === '10' && posted.get('items-0-title') === 'First saved',
                  'first saved row retains its slot and primary key');
            check(posted.get('items-1-id') === '20' && posted.get('items-1-title') === 'Second saved',
                  'second saved row retains its slot and primary key');
            check(posted.get('items-TOTAL_FORMS') === '3' && posted.get('items-2-title') === 'Kept extra',
                  'surviving extra now uses the first extra slot');
            check(!posted.has('items-3-title') && !get('id_items-3-title'), 'old extra slot removed');
            const extra = get('kept-extra');
            check(extra.querySelector('input').id === 'id_items-2-title', 'extra input ID compacted');
            check(extra.querySelector('label').htmlFor === 'id_items-2-title', 'label stays linked');
            check(extra.dataset.prefix === 'items-2', 'row wrapper prefix compacted');
            check(extra.querySelector('[data-prefix]').dataset.prefix === 'items-2', 'prefix compacted');
            """,
        )

    def test_formset_remove_without_delete_control_keeps_plain_initial_row(self):
        self.run_browser(
            """
            <input id="id_items-INITIAL_FORMS" value="1">
            <input id="id_items-TOTAL_FORMS" value="1">
            <div data-formset-container data-formset-prefix="items">
              <div data-formset-form id="initial">
                <input name="items-0-title" value="Initial value">
                <button id="remove" data-formset-remove="items">Remove</button>
              </div>
            </div>
            <template id="empty_items_form"><div data-formset-form></div></template>
            """
            + formset_manager_script_tag(),
            """
            get('remove').click();
            check(!!get('initial') && visible('initial'), 'initial row without DELETE stays visible');
            check(get('id_items-TOTAL_FORMS').value === '1', 'initial row remains in the total');
            """,
        )

    def test_filterable_list_search_and_clear(self):
        self.run_browser(
            """
            <input id="search" data-filter-input="name"><button id="clear" data-filter-clear>Clear</button>
            <span id="count" data-filter-count></span><div id="empty" data-filter-no-results>No results</div>
            <div data-filterable-list="names"><div id="alpha" data-filterable-item data-name="Alpha">Alpha</div>
            <div id="beta" data-filterable-item data-name="Beta">Beta</div></div>
            """
            + filterable_list_script_tag(),
            """
            check(visible('alpha') && visible('beta'), 'initial items visible');
            change('search', 'ALP');
            check(visible('alpha') && !visible('beta'), 'case insensitive filtering');
            change('search', 'missing');
            check(!visible('alpha') && !visible('beta') && visible('empty'), 'empty state');
            get('clear').click();
            check(get('search').value === '' && visible('alpha') && visible('beta'), 'clear restores all');
            """,
        )

    def test_filterable_lists_scope_controls_and_share_unscoped_filters(self):
        self.run_browser(
            """
            <input id="shared" data-filter-input="summary">
            <input id="left-search" data-filter-input="name" data-filter-list="left">
            <select id="left-kind" data-filter-select="kind" data-filter-list="left">
              <option value=""></option><option value="second">Second</option>
            </select>
            <button id="left-clear" data-filter-clear data-filter-list="left">Clear left</button>
            <span id="left-count" data-filter-count data-filter-list="left"></span>
            <div id="left-empty" data-filter-no-results data-filter-list="left" hidden></div>
            <div data-filterable-list="left">
              <div id="left-first" data-filterable-item data-name="Alpha"
                   data-kind="first" data-summary="common">Alpha</div>
              <div id="left-second" data-filterable-item data-name="Beta"
                   data-kind="second" data-summary="other">Beta</div>
            </div>
            <input id="right-search" data-filter-input="name" data-filter-list="right">
            <select id="right-kind" data-filter-select="kind" data-filter-list="right">
              <option value=""></option><option value="second">Second</option>
            </select>
            <button id="right-clear" data-filter-clear data-filter-list="right">Clear right</button>
            <span id="right-count" data-filter-count data-filter-list="right"></span>
            <div id="right-empty" data-filter-no-results data-filter-list="right" hidden></div>
            <div data-filterable-list="right">
              <div id="right-first" data-filterable-item data-name="Alpha"
                   data-kind="first" data-summary="common">Alpha</div>
              <div id="right-second" data-filterable-item data-name="Gamma"
                   data-kind="second" data-summary="other">Gamma</div>
            </div>
            """
            + filterable_list_script_tag(),
            """
            change('left-search', 'alpha');
            check(visible('left-first') && !visible('left-second'), 'left text filter applies');
            check(visible('right-first') && visible('right-second'), 'left text stays scoped');
            check(get('left-count').textContent === '1 of 2 shown', 'left count changed');
            check(get('right-count').textContent === '2 of 2 shown', 'right count stays scoped');
            change('right-kind', 'second');
            check(!visible('right-first') && visible('right-second'), 'right select applies');
            check(visible('left-first'), 'right select stays scoped');
            change('left-kind', 'second');
            check(visible('left-empty') && !visible('right-empty'), 'empty state stays scoped');
            check(get('left-count').textContent === '0 of 2 shown', 'left zero count');
            get('left-clear').click();
            check(get('left-search').value === '' && get('left-kind').value === '', 'left cleared');
            check(visible('left-first') && visible('left-second'), 'left restored');
            check(get('right-kind').value === 'second' && !visible('right-first'), 'right kept');
            get('right-clear').click();
            check(visible('right-first') && visible('right-second'), 'right clear restores right');
            change('shared', 'common');
            check(visible('left-first') && !visible('left-second'), 'shared filter updates left');
            check(visible('right-first') && !visible('right-second'), 'shared filter updates right');
            change('right-kind', 'second');
            check(visible('right-empty'), 'shared and scoped filters combine');
            get('left-clear').click();
            check(get('shared').value === '', 'clear resets applicable shared filter');
            check(get('right-kind').value === 'second' && visible('right-second'),
                  'shared reset refreshes right without clearing its own controls');
            check(!visible('right-empty') && get('right-count').textContent === '1 of 2 shown',
                  'right feedback updates after shared reset');
            """,
        )

    def test_nested_filterable_list_owns_its_items(self):
        self.run_browser(
            """
            <input id="search" data-filter-input="name" data-filter-list="outer">
            <span id="outer-count" data-filter-count data-filter-list="outer"></span>
            <span id="inner-count" data-filter-count data-filter-list="inner"></span>
            <div data-filterable-list="outer">
              <div id="outer-item" data-filterable-item data-name="Outer">Outer</div>
              <div data-filterable-list="inner">
                <div id="inner-item" data-filterable-item data-name="Inner">Inner</div>
              </div>
            </div>
            """
            + filterable_list_script_tag(),
            """
            change('search', 'missing');
            check(!visible('outer-item'), 'outer-only filter applies to outer item');
            check(visible('inner-item'), 'outer-only filter leaves nested list item visible');
            check(get('outer-count').textContent === '0 of 1 shown', 'outer count owns its item');
            check(get('inner-count').textContent === '1 of 1 shown', 'inner count owns its item');
            """,
        )

    def test_filterable_list_shared_count_ignores_a_list_removed_by_htmx_swap(self):
        self.run_browser(
            """
            <span id="count" data-filter-count></span>
            <input id="search" data-filter-input="name" data-filter-list="kept">
            <button id="clear" data-filter-clear data-filter-list="kept">Clear</button>
            <div data-filterable-list="kept">
              <div id="item" data-filterable-item data-name="Kept">Kept</div>
            </div>
            <div id="removed" data-filterable-list="removed">
              <div data-filterable-item>First</div>
              <div data-filterable-item>Second</div>
            </div>
            """
            + filterable_list_script_tag(),
            """
            change('search', 'missing');
            check(!visible('item'), 'surviving list is filtered');
            get('removed').remove();
            document.body.dispatchEvent(new Event('htmx:afterSwap', {bubbles: true}));
            get('clear').click();
            check(visible('item'), 'clear restores the surviving list');
            check(get('count').textContent === '1 of 1 shown',
                  'shared count ignores detached list: ' + get('count').textContent);
            """,
        )

    def test_filterable_list_refreshes_reinserted_node_after_htmx_swap(self):
        self.run_browser(
            """
            <input id="shared" data-filter-input="name">
            <div data-filterable-list="first">
              <div id="apple" data-filterable-item data-name="Apple">Apple</div>
            </div>
            <div id="reinserted" data-filterable-list="second">
              <div id="berry" data-filterable-item data-name="Berry">Berry</div>
            </div>
            """
            + filterable_list_script_tag(),
            """
            check(visible('berry'), 'second list starts visible');
            const second = get('reinserted');
            const parent = second.parentElement;
            second.remove();
            change('shared', 'apple');
            check(visible('apple'), 'first list uses the current shared filter');
            parent.appendChild(second);
            document.body.dispatchEvent(new Event('htmx:afterSwap', {bubbles: true}));
            check(!visible('berry'), 'reinserted list applies current filter before another input');
            """,
        )

    def test_filterable_list_uses_replacement_controls_after_htmx_swap(self):
        self.run_browser(
            """
            <div id="filters">
              <input id="old-search" data-filter-input="name" data-filter-list="names">
            </div>
            <div data-filterable-list="names">
              <div id="apple" data-filterable-item data-name="Apple">Apple</div>
              <div id="berry" data-filterable-item data-name="Berry">Berry</div>
            </div>
            <template id="replacement">
              <input id="search" data-filter-input="name" data-filter-list="names">
              <button id="clear" data-filter-clear data-filter-list="names">Clear</button>
              <span id="count" data-filter-count data-filter-list="names"></span>
              <div id="empty" data-filter-no-results data-filter-list="names" hidden></div>
            </template>
            """
            + filterable_list_script_tag(),
            """
            change('old-search', 'apple');
            check(visible('apple') && !visible('berry'), 'original control filters the list');
            const filters = get('filters');
            filters.replaceChildren(get('replacement').content.cloneNode(true));
            filters.dispatchEvent(new Event('htmx:afterSwap', {bubbles: true}));
            check(visible('apple') && visible('berry'), 'detached search no longer applies');
            check(get('count').textContent === '2 of 2 shown', 'replacement count initialized');
            change('search', 'missing');
            check(!visible('apple') && !visible('berry'), 'replacement input filters the list');
            check(visible('empty'), 'replacement empty state appears');
            check(get('count').textContent === '0 of 2 shown', 'replacement count updates');
            get('clear').click();
            check(get('search').value === '' && visible('apple') && visible('berry'),
                  'replacement clear resets the list');
            check(!visible('empty'), 'replacement empty state clears');
            """,
        )

    def test_filterable_list_replacements_do_not_duplicate_shared_input_updates(self):
        self.run_browser(
            """
            <input id="search" data-filter-input="name">
            <div id="list" data-filterable-list="names">
              <div id="apple" data-filterable-item data-name="Apple">Apple</div>
              <div id="berry" data-filterable-item data-name="Berry">Berry</div>
            </div>
            """
            + filterable_list_script_tag(),
            """
            for (let index = 0; index < 2; index++) {
                const oldList = get('list');
                const newList = oldList.cloneNode(true);
                oldList.replaceWith(newList);
                newList.dispatchEvent(new Event('htmx:afterSwap', {bubbles: true}));
            }
            const manager = window.FilterableList;
            const updateFilters = manager.updateFilters;
            let updates = 0;
            manager.updateFilters = function (...args) {
                if (args[0] === 'names') updates++;
                return updateFilters.apply(this, args);
            };
            get('search').value = 'apple';
            get('search').dispatchEvent(new Event('input', {bubbles: true}));
            check(visible('apple') && !visible('berry'), 'the latest list filters');
            check(updates === 1, 'one shared input updates the current list once: ' + updates);
            """,
        )

    def test_filterable_list_count_token_select_and_hidden_empty_state(self):
        self.run_browser(
            """
            <select id="line" data-filter-select="lines" data-filter-match="token">
              <option value=""></option><option value="mta">Mage</option><option value="wta">W</option>
            </select>
            <select id="kind" data-filter-select="kind"><option value=""></option>
              <option value="merit">Merit</option></select>
            <span id="count" data-filter-count>2 of 2 shown</span>
            <div id="empty" data-filter-no-results hidden>No results</div>
            <table><tbody data-filterable-list="mfs">
              <tr id="both" data-filterable-item data-lines="mta wta" data-kind="merit"><td>A</td></tr>
              <tr id="mage" data-filterable-item data-lines="mta" data-kind="flaw"><td>B</td></tr>
            </tbody></table>
            """
            + filterable_list_script_tag(),
            """
            check(get('count').textContent === '2 of 2 shown', 'initial count');
            check(!visible('empty'), 'hidden empty state stays hidden');
            change('line', 'wta');
            check(visible('both') && !visible('mage'), 'token match on a multi-valued item');
            check(get('count').textContent === '1 of 2 shown', 'count follows the filter');
            change('line', 'mta');
            check(visible('both') && visible('mage'), 'token shared by both items');
            change('kind', 'merit');
            check(visible('both') && !visible('mage'), 'plain select stays an exact match');
            get('both').dataset.kind = 'flaw';
            change('kind', 'merit');
            check(visible('empty') && !get('empty').hidden, 'empty state revealed');
            check(get('count').textContent === '0 of 2 shown', 'zero count');
            change('kind', '');
            change('line', '');
            check(!visible('empty') && get('count').textContent === '2 of 2 shown', 'reset');
            """,
        )

    def test_filterable_list_checkbox_modes_and_numeric_maximum(self):
        self.run_browser(
            """
            <div id="mode" data-filter-mode="all">
              <input id="red" type="checkbox" value="red" data-filter-checkbox="tag">
              <input id="blue" type="checkbox" value="blue" data-filter-checkbox="tag">
            </div>
            <input id="maximum" type="number" data-filter-max="cost">
            <button id="clear" data-filter-clear>Clear</button>
            <div data-filterable-list="colors">
              <div id="direct" data-filterable-item data-tag="red" data-cost="1">Direct</div>
              <div id="underscore" data-filterable-item data-tag_blue="true"
                   data-cost="2">Underscore</div>
              <div id="hyphen" data-filterable-item data-tag-red="true" data-tag-blue="true"
                   data-cost="3">Hyphen</div>
              <div id="unmarked" data-filterable-item>Unmarked</div>
            </div>
            """
            + filterable_list_script_tag(),
            """
            const setMode = mode => {
                get('mode').dataset.filterMode = mode;
                get('red').dispatchEvent(new Event('change', {bubbles:true}));
            };
            get('red').click();
            check(visible('direct') && visible('hyphen') && !visible('unmarked'),
                  'direct and hyphen checkbox spellings match');
            get('blue').click();
            check(!visible('direct') && !visible('underscore') && visible('hyphen'),
                  'all mode requires both values');
            setMode('any');
            check(visible('direct') && visible('underscore') && visible('hyphen'),
                  'any mode includes underscore spelling');
            change('maximum', '2');
            check(visible('direct') && visible('underscore') && !visible('hyphen'),
                  'maximum is inclusive and combines with checkboxes');
            change('maximum', '0');
            check(!visible('direct') && !visible('underscore'), 'zero is an active maximum');
            setMode('none');
            check(visible('unmarked') && !visible('hyphen'), 'none mode excludes checked values');
            get('clear').click();
            check(!get('red').checked && !get('blue').checked && get('maximum').value === '',
                  'clear resets checkbox and maximum controls');
            check(visible('direct') && visible('underscore') && visible('hyphen'),
                  'checkbox and maximum clear restores items');
            """,
        )

    def test_attribute_validator_allocation_and_constraints(self):
        names = (
            "strength",
            "dexterity",
            "stamina",
            "charisma",
            "manipulation",
            "appearance",
            "perception",
            "intelligence",
            "wits",
        )
        form = forms.Form()
        form.fields = {name: forms.IntegerField(initial=1) for name in names}
        body = render_to_string(
            "characters/core/attribute_block/form.html",
            {"form": form, "primary": 7, "secondary": 5, "tertiary": 3},
        )
        self.run_browser(
            body,
            """
            check(get('total-remaining').textContent.includes('15 points remaining'), 'initial budget');
            for (const [name, value] of Object.entries({strength:4, dexterity:3, stamina:3,
                charisma:3, manipulation:3, appearance:2, perception:2, intelligence:2, wits:2})) {
                change('id_' + name, String(value));
            }
            check(get('total-remaining').textContent.includes('Complete!'), 'valid 10/8/6 distribution');
            check(get('id_strength').max === '4', 'cannot exceed category limit');
            change('id_strength', '5');
            check(get('total-remaining').textContent.includes('1 point over limit'), 'over allocation');
            """,
            form.media,
        )

    def test_page_media_at_bottom_combines_chained_metadata_and_conditional_fields(self):
        class CombinedForm(ConditionalFieldsMixin, forms.Form):
            category = forms.ChoiceField(
                choices=[("", "Choose"), ("background", "Background")],
                widget=ChainedSelect(
                    chain_name="combined",
                    choices_tree={
                        "category:background": [
                            {
                                "value": "allies",
                                "label": "Allies",
                                "metadata": {"poolable": "true"},
                            },
                            {
                                "value": "contacts",
                                "label": "Contacts",
                                "metadata": {"poolable": "false"},
                            },
                        ]
                    },
                ),
            )
            example = forms.ChoiceField(
                choices=[],
                widget=ChainedSelect(
                    chain_name="combined",
                    chain_position=1,
                    parent_field="category",
                    attrs={"data-metadata-select": "true"},
                ),
            )
            # Load the metadata manager through another widget on the same form.
            rating = forms.ChoiceField(choices=[("1", "One")], widget=OptionMetadataSelect)
            pooled = forms.BooleanField(required=False)
            conditional_fields = {
                "pooled": {"visible_when": {"example": {"metadata_truthy": "poolable"}}}
            }

        page = Template(
            """
            {% load widget_media %}
            {{ form.category }}{{ form.example }}{{ form.rating }}
            <div id="pooled_wrap">{{ form.pooled }}</div>
            {{ form.conditional_js }}
            {% page_media %}
        """
        ).render(Context({"form": CombinedForm()}))
        self.run_browser(
            page,
            """
            check(!visible('pooled_wrap'), 'conditional state initialized at bottom');
            change('id_category', 'background');
            check(get('id_example').options.length === 3, 'chained options populated');
            let metadataEvents = 0;
            get('id_example').addEventListener('metadata:change', () => metadataEvents++);
            change('id_example', 'allies');
            check(visible('pooled_wrap'), 'metadata enables conditional field');
            change('id_example', 'contacts');
            check(!visible('pooled_wrap'), 'metadata hides conditional field');
            check(metadataEvents === 2, 'one metadata event per selection');
            const sources = Array.from(document.scripts).filter(s => s.src).map(s => s.src);
            check(sources.length === 3 && new Set(sources).size === 3, 'combined media deduplicated');
        """,
        )

    def test_formset_tag_initializes_new_row_widgets_with_bottom_media(self):
        class RowForm(forms.Form):
            choice = forms.ChoiceField(
                choices=[("a", "A"), ("b", "B")],
                widget=OptionMetadataSelect,
            )
            create = forms.BooleanField(required=False, widget=CreateOrSelectWidget)

        formset = forms.formset_factory(RowForm, extra=0)(prefix="rows")
        page = Template(
            """
            {% load formset_tags widget_media %}
            {% formset formset %}
                {{ subform.choice }}{{ subform.create }}
                <div id="select-{{ subform.prefix }}"
                     data-create-or-select-container="{{ subform.create.html_name }}"
                     data-create-or-select-mode="select">Existing</div>
                <div id="create-{{ subform.prefix }}"
                     data-create-or-select-container="{{ subform.create.html_name }}"
                     data-create-or-select-mode="create">New</div>
            {% endformset %}
            {% page_media %}
        """
        ).render(Context({"formset": formset}))
        self.run_browser(
            page,
            """
            document.querySelector('[data-formset-add]').click();
            check(get('id_rows-TOTAL_FORMS').value === '1', 'empty formset adds row');
            check(visible('select-rows-0') && !visible('create-rows-0'), 'new toggle initialized');
            get('id_rows-0-create').click();
            check(!visible('select-rows-0') && visible('create-rows-0'), 'new toggle responds');
            let changes = 0;
            get('id_rows-0-choice').addEventListener('metadata:change', () => changes++);
            change('id_rows-0-choice', 'b');
            check(changes === 1, 'new metadata widget has one listener');
        """,
        )

    def test_chained_formset_rows_keep_individual_choice_trees(self):
        class MeritFlawRow(ChainedSelectMixin, forms.Form):
            mf = ChainedChoiceField(choices=[("", "Choose"), ("merit", "Merit")])
            rating = ChainedChoiceField(parent_field="mf")

            def __init__(self, *args, **kwargs):
                super().__init__(*args, **kwargs)
                self.fields["rating"].choices_map = {"merit": [(self.prefix, "Rating")]}
                self.rebuild_chains()

        formset = forms.formset_factory(MeritFlawRow, extra=2)(prefix="merit_flaw")
        page = Template(
            """
            {% load formset_tags widget_media %}
            <form>
              {% formset formset %}
                {{ subform.mf }}{{ subform.rating }}
              {% endformset %}
            </form>
            {% page_media %}
            """
        ).render(Context({"formset": formset}))
        self.run_browser(
            page,
            """
            const parentId = row => 'id_merit_flaw-' + row + '-mf';
            const option = row => get('id_merit_flaw-' + row + '-rating').options[1]?.value;
            const choose = row => change(parentId(row), 'merit');
            const add = document.querySelector('[data-formset-add="merit_flaw"]');

            choose(0);
            check(option(0) === 'merit_flaw-0', 'first row uses its own choice tree');
            check(!option(1), 'unselected second row stays empty');
            choose(1);
            check(option(1) === 'merit_flaw-1', 'second row uses its own choice tree');
            add.click();
            choose(2);
            check(option(2) === 'merit_flaw-2', 'added row uses its own choice tree');
            check(option(0) === 'merit_flaw-0' && option(1) === 'merit_flaw-1',
                  'adding and changing a row leaves earlier rows alone');

            get(parentId(0)).closest('[data-formset-form]')
                .querySelector('[data-formset-remove]').click();
            change(parentId(0), '');
            choose(0);
            check(option(0) === 'merit_flaw-1', 'compacted row keeps its original choice tree');
            check(option(1) === 'merit_flaw-2', 'its compacted sibling stays unchanged');
            add.click();
            choose(2);
            check(option(2) === 'merit_flaw-2' && option(0) === 'merit_flaw-1',
                  'reusing a row index does not overwrite another row');
            change(parentId(1), '');
            check(!option(1) && option(2) === 'merit_flaw-2',
                  'compacted row can reset without affecting the row that reused its old index');
            """,
        )

    def test_chained_ajax_ignores_late_responses_after_newer_values_and_reset(self):
        root = ChainedSelect(
            chain_name="remote",
            form_path="allowed.Form",
            choices=[("", "Choose"), ("old", "Old"), ("new", "New")],
        )
        child = ChainedSelect(
            chain_name="remote",
            chain_position=1,
            parent_field="parent",
            ajax_url=reverse("__chained_select_ajax__"),
        )
        self.run_browser(
            root.render("parent", "", {"id": "parent"})
            + child.render("child", "", {"id": "child"}),
            """
            const pending = new Map();
            window.fetch = url => new Promise(resolve => {
                pending.set(new URL(url).searchParams.get('parent_value'), resolve);
            });
            const complete = async value => {
                pending.get(value)({ok: true, json: async () => ({choices: [
                    {value, label: value}
                ]})});
                await new Promise(resolve => setTimeout(resolve, 20));
            };
            const option = () => get('child').options[1]?.value;
            change('parent', 'old');
            change('parent', 'new');
            await complete('new');
            check(option() === 'new', 'newer response populated child');
            await complete('old');
            check(option() === 'new', 'late response cannot replace newer options');

            change('parent', 'old');
            change('parent', '');
            check(!option() && !get('child').disabled, 'empty parent resets child immediately');
            await complete('old');
            check(!option() && !get('child').disabled, 'late response cannot undo reset');
            """,
            root.media + child.media,
        )

    def test_chained_ajax_ignores_stale_grandchild_error_after_ancestor_reset(self):
        root = ChainedSelect(
            chain_name="remote",
            form_path="allowed.Form",
            choices=[("", "Choose"), ("old", "Old"), ("new", "New")],
            choices_tree={
                "parent:old": [{"value": "old-child", "label": "Old child"}],
                "parent:new": [{"value": "new-child", "label": "New child"}],
            },
        )
        child = ChainedSelect(chain_name="remote", chain_position=1, parent_field="parent")
        grandchild = ChainedSelect(
            chain_name="remote",
            chain_position=2,
            parent_field="child",
            ajax_url=reverse("__chained_select_ajax__"),
            empty_label="Choose a grandchild",
        )
        self.run_browser(
            root.render("parent", "", {"id": "parent"})
            + child.render("child", "", {"id": "child"})
            + grandchild.render("grandchild", "", {"id": "grandchild"}),
            """
            const pending = new Map();
            window.fetch = url => new Promise(resolve => {
                pending.set(new URL(url).searchParams.get('parent_value'), resolve);
            });
            const errors = [];
            console.error = (_, error) => errors.push(error.message);
            const fail = async (value, message) => {
                pending.get(value)({ok: false, status: 500, json: async () => ({error: message})});
                await new Promise(resolve => setTimeout(resolve, 20));
            };
            const grandchild = get('grandchild');
            change('parent', 'old');
            change('child', 'old-child');
            check(grandchild.disabled, 'initial grandchild request is pending');

            change('parent', 'new');
            check(!grandchild.disabled && grandchild.options[0].text === 'Choose a grandchild',
                  'changing the ancestor resets the pending grandchild');
            change('child', 'new-child');
            await fail('old-child', 'stale error');
            check(grandchild.disabled && grandchild.options[0].text === 'Loading...',
                  'stale error cannot re-enable or change the pending grandchild');
            check(errors.length === 0, 'stale error is ignored');

            await fail('new-child', 'Could not load options');
            check(!grandchild.disabled && grandchild.options.length === 1
                  && grandchild.options[0].text === 'Error loading', 'current error restores control');
            check(errors.join() === 'Could not load options', 'current JSON error feedback is read');
            """,
            root.media + child.media + grandchild.media,
        )

    def test_chained_ajax_resets_requests_invalidated_by_dom_changes(self):
        root = ChainedSelect(
            chain_name="remote",
            form_path="allowed.Form",
            choices=[("", "Choose"), ("old", "Old"), ("new", "New")],
        )
        middle = ChainedSelect(chain_name="remote", chain_position=1, parent_field="parent")
        child = ChainedSelect(
            chain_name="remote",
            chain_position=2,
            parent_field="parent",
            ajax_url=reverse("__chained_select_ajax__"),
            empty_label="Choose a child",
        )
        page = (
            '<form id="mount"><div id="row" data-formset-form>'
            + root.render("rows-0-parent", "", {"id": "parent"})
            + child.render("rows-0-child", "", {"id": "child"})
            + '</div></form><template id="extra">'
            + middle.render("rows-0-middle", "", {"id": "middle"})
            + "</template>"
        )
        self.run_browser(
            page,
            """
            const pending = [];
            window.fetch = () => new Promise(resolve => pending.push(resolve));
            const finish = async () => {
                pending.shift()({ok: true, json: async () => ({choices: [
                    {value: 'obsolete', label: 'Obsolete'}
                ]})});
                await new Promise(resolve => setTimeout(resolve, 20));
            };
            const row = get('row');
            const child = get('child');
            const reset = () => !child.disabled && child.value === ''
                && child.options.length === 1 && child.options[0].text === 'Choose a child';
            const swap = () => row.dispatchEvent(new Event('htmx:afterSwap', {bubbles: true}));
            const failures = [];

            change('parent', 'old');
            check(child.disabled && pending.length === 1, 'request starts before detachment');
            row.remove();
            await finish();
            get('mount').appendChild(row);
            swap();
            if (!reset()) failures.push('reinserted row must show the enabled empty option');

            change('parent', 'new');
            check(child.disabled && pending.length === 1, 'request starts before insertion');
            row.insertBefore(get('extra').content.firstElementChild.cloneNode(true), child);
            swap();
            await finish();
            if (!reset()) failures.push('inserted intermediate makes the old child response stale');
            check(!failures.length, failures.join(' / '));
            """,
            root.media + middle.media + child.media,
        )

    def test_chained_ajax_request_protocol_and_response_metadata(self):
        ajax_url = reverse("__chained_select_ajax__")
        root = ChainedSelect(
            chain_name="remote",
            form_path="allowed.Form",
            choices=[("", "Choose"), ("a & b", "A & B")],
        )
        child = ChainedSelect(
            chain_name="remote",
            chain_position=1,
            parent_field="parent",
            ajax_url=ajax_url,
        )
        self.run_browser(
            root.render("parent", "", {"id": "parent"})
            + child.render("child", "", {"id": "child"})
            + str(root.media + child.media),
            """
            let requested, headers;
            window.fetch = async (url, options) => {
                requested = new URL(url);
                headers = options.headers;
                return {ok: true, json: async () => ({choices: [
                    {value: 'one', label: 'Remote choice', metadata: {poolable: 'true'}}
                ]})};
            };
            change('parent', 'a & b');
            check(get('child').disabled, 'child disabled during request');
            await new Promise(resolve => setTimeout(resolve, 20));
            check(requested.pathname === get('child').dataset.ajaxUrl, 'endpoint unchanged');
            check(requested.searchParams.get('field') === 'child', 'child field sent');
            check(requested.searchParams.get('parent_value') === 'a & b', 'parent value encoded');
            check(requested.searchParams.get('form') === 'allowed.Form', 'form allowlist identifier sent');
            check(headers['X-Requested-With'] === 'XMLHttpRequest', 'AJAX header sent');
            check(!get('child').disabled && get('child').options.length === 2, 'response populated child');
            check(get('child').options[1].dataset.poolable === 'true', 'response metadata preserved');
            change('parent', '');
            check(!get('child').disabled && get('child').options.length === 1, 'empty parent resets child');
        """,
        )


if __name__ == "__main__":
    settings.configure(
        SECRET_KEY="browser-fixtures",
        STATIC_URL="/static/",
        ROOT_URLCONF="widgets.urls",
        INSTALLED_APPS=["django.contrib.staticfiles", "widgets"],
        STATICFILES_DIRS=[
            ROOT / "source_static",
            ROOT / "characters" / "static",
            ROOT / "core" / "static",
        ],
        TEMPLATES=[
            {
                "BACKEND": "django.template.backends.django.DjangoTemplates",
                "DIRS": [ROOT / "characters" / "templates"],
                "APP_DIRS": True,
                "OPTIONS": {"libraries": {"dots": "core.templatetags.dots"}},
            }
        ],
    )
    django.setup()
    unittest.main(verbosity=2)
