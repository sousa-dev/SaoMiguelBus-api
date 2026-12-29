"""A trail the authorities closed must never look open here."""

from __future__ import annotations

from datetime import timedelta
from unittest.mock import patch

from django.test import SimpleTestCase, TestCase
from django.utils import timezone

from tenancy.services import for_island, get_or_create_default_island
from trails.alerts_sync import (
    AlertsPageChanged,
    parse_alerts,
    ref_key,
    sync_trail_alerts,
)
from trails.models import Trail
from trails.services import get_trail, list_trails


def page(closed='', maintenance='There aren\'t any closed trails.'):
    return (
        '<nav><a href="/en/x">PRC99SMI</a></nav><div>The following trails are\n'
        f' temporarily closed.</div>{closed}<div>The following trails are open, '
        f'but undergoing maintenance</div>{maintenance}'
    )


def row(ref):
    return (f'<a href="/en/trails-azores/sao-miguel/x">X '
            f'<span class="views-field-field-trail-code">{ref}</span></a>')


class ParseTests(SimpleTestCase):
    def test_zero_padding_and_prc_are_the_same_trail(self):
        self.assertEqual(ref_key('PRC09SMI'), ref_key('PRC9SMI'))
        self.assertEqual(ref_key('PR9SMI'), ref_key('PRC9SMI'))
        self.assertNotEqual(ref_key('PRC9SMI'), ref_key('PRC9SMA'))
        self.assertIsNone(ref_key('trail-a'))

    def test_sections_are_kept_apart(self):
        closed, maintenance = parse_alerts(page(row('PRC09SMI'), row('PR3SMI')))
        self.assertEqual(closed, {(False, 9, 'SMI')})
        self.assertEqual(maintenance, {(False, 3, 'SMI')})

    def test_no_closures_is_a_valid_answer(self):
        self.assertEqual(parse_alerts(page())[0], set())

    def test_a_changed_page_is_an_error_not_an_all_clear(self):
        for html in ('<html>Maintenance</html>',
                     page('<a href="/en/trails-azores/sao-miguel/x">Sanguinho</a>')):
            with self.assertRaises(AlertsPageChanged):
                parse_alerts(html)


class SyncTests(TestCase):
    def setUp(self):
        self.island = get_or_create_default_island()
        self.trails = {
            ref: Trail.objects.create(
                island=self.island, source_ref=ref, name=ref,
                description_pt='Texto', description_en='Text',
            )
            for ref in ('PRC9SMI', 'PR3SMI', 'GR9SMI')
        }

    def _sync(self, html):
        with patch('trails.alerts_sync._get_html', return_value=html):
            return sync_trail_alerts()

    def _detail(self, ref):
        with for_island(self.island):
            return get_trail(self.trails[ref].pk)

    def test_closed_trail_says_so_everywhere(self):
        self.assertEqual(
            self._sync(page(row('PRC09SMI'))),
            {'closed': 1, 'maintenance': 0, 'not_listed': 2},
        )
        detail = self._detail('PRC9SMI')
        self.assertEqual(detail['status'], 'closed')
        self.assertTrue(detail['descriptionPt'].startswith('TRILHO ENCERRADO'))
        self.assertTrue(detail['descriptionEn'].startswith('TRAIL CLOSED'))
        self.assertTrue(detail['descriptionPt'].endswith('Texto'))
        with for_island(self.island):
            listed = {t['sourceRef']: t['status'] for t in list_trails()['trails']}
        self.assertEqual(listed, {
            'PRC9SMI': 'closed', 'PR3SMI': 'not_listed', 'GR9SMI': 'not_listed',
        })

    def test_reopening_removes_the_notice(self):
        self._sync(page(row('PRC09SMI')))
        self._sync(page())
        self.assertEqual(self._detail('PRC9SMI')['status'], 'not_listed')
        self.assertEqual(self._detail('PRC9SMI')['descriptionEn'], 'Text')

    def test_a_broken_page_keeps_what_we_knew(self):
        self._sync(page(row('PRC09SMI')))
        with self.assertRaises(AlertsPageChanged):
            self._sync('<html></html>')
        self.assertEqual(self._detail('PRC9SMI')['status'], 'closed')

    def test_old_information_is_only_trusted_when_it_warns(self):
        self._sync(page(row('PRC09SMI')))
        Trail.objects.update(status_checked_at=timezone.now() - timedelta(days=5))
        self.assertEqual(self._detail('PRC9SMI')['status'], 'closed')
        self.assertEqual(self._detail('PR3SMI')['status'], 'unknown')

    def test_never_checked_is_unknown(self):
        self.assertEqual(self._detail('PR3SMI')['status'], 'unknown')
