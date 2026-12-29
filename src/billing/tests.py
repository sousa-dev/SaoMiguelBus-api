"""Tests for unified entitlement resolution + legacy honoring + webhook."""

from __future__ import annotations

from django.contrib.auth import get_user_model
from django.test import override_settings
from django.utils import timezone
from rest_framework.test import APITestCase

from billing import services
from billing.models import Entitlement, Subscription

User = get_user_model()


class EntitlementServiceTests(APITestCase):
    def setUp(self):
        self.user = User.objects.create_user(username='u@x.com', email='u@x.com', password='x')

    def test_ensure_legacy_is_idempotent(self):
        Subscription.objects.create(email='u@x.com', is_active=True)
        services.ensure_legacy_entitlement(self.user)
        services.ensure_legacy_entitlement(self.user)
        self.assertEqual(self.user.entitlements.filter(source='legacy_email').count(), 1)
        self.assertEqual(services.resolve_entitlement(self.user).source, 'legacy_email')

    def test_revoke_returns_free(self):
        ent = Entitlement.objects.create(user=self.user, source='manual', tier='premium', status='active')
        self.assertIsNotNone(services.resolve_entitlement(self.user))
        ent.status = 'canceled'
        ent.save()
        self.assertIsNone(services.resolve_entitlement(self.user))

    def test_priority_paid_over_legacy(self):
        Entitlement.objects.create(user=self.user, source='legacy_email', tier='premium', status='active')
        Entitlement.objects.create(user=self.user, source='revenuecat', tier='premium', status='active', platform='ios')
        self.assertEqual(services.resolve_entitlement(self.user).source, 'revenuecat')

    def test_expired_period_excluded(self):
        Entitlement.objects.create(
            user=self.user, source='revenuecat', tier='premium', status='active',
            current_period_end=timezone.now() - timezone.timedelta(days=1),
        )
        self.assertIsNone(services.resolve_entitlement(self.user))

    def test_manage_via(self):
        legacy = Entitlement(source='legacy_email')
        stripe = Entitlement(source='stripe')
        rc_ios = Entitlement(source='revenuecat', platform='ios')
        rc_android = Entitlement(source='revenuecat', platform='android')
        rc_web = Entitlement(source='revenuecat', platform='web')
        self.assertEqual(services.manage_via(legacy), 'none')
        self.assertEqual(services.manage_via(stripe), 'stripe')
        self.assertEqual(services.manage_via(rc_ios), 'app_store')
        self.assertEqual(services.manage_via(rc_android), 'play_store')
        self.assertEqual(services.manage_via(rc_web), 'web')
        self.assertEqual(services.manage_via(None), 'none')

    def test_verify_subscription_lowercases(self):
        Subscription.objects.create(email='maria@example.com', is_active=True)
        result = services.verify_subscription(email='Maria@Example.com')
        self.assertTrue(result['hasActiveSubscription'])


class EntitlementEndpointTests(APITestCase):
    def setUp(self):
        self.user = User.objects.create_user(username='e@x.com', email='e@x.com', password='x')

    def test_legacy_premium_response(self):
        Subscription.objects.create(email='e@x.com', is_active=True)
        services.ensure_legacy_entitlement(self.user)
        self.client.force_authenticate(self.user)
        resp = self.client.get('/api/v3/billing/entitlement')
        self.assertEqual(resp.status_code, 200)
        self.assertEqual(resp.data['tier'], 'premium')
        self.assertEqual(resp.data['source'], 'legacy_email')
        self.assertEqual(resp.data['manageVia'], 'none')

    def test_free_response_when_no_entitlement(self):
        self.client.force_authenticate(self.user)
        resp = self.client.get('/api/v3/billing/entitlement')
        self.assertEqual(resp.status_code, 200)
        self.assertEqual(resp.data['tier'], 'free')

    def test_unauthenticated_rejected(self):
        self.assertEqual(self.client.get('/api/v3/billing/entitlement').status_code, 401)

    def test_compat_verify_mixed_case(self):
        Subscription.objects.create(email='compat@x.com', is_active=True)
        resp = self.client.post('/api/v1/subscription/verify/', {'email': 'Compat@X.com'}, format='json')
        self.assertEqual(resp.status_code, 200)
        self.assertTrue(resp.data['hasActiveSubscription'])


@override_settings(REVENUECAT_WEBHOOK_SECRET='shh')
class RevenueCatWebhookTests(APITestCase):
    def setUp(self):
        self.user = User.objects.create_user(username='rc@x.com', email='rc@x.com', password='x')

    def test_signed_active_event_creates_entitlement(self):
        payload = {
            'event': {
                'type': 'INITIAL_PURCHASE',
                'app_user_id': str(self.user.id),
                'store': 'APP_STORE',
                'expiration_at_ms': int((timezone.now() + timezone.timedelta(days=30)).timestamp() * 1000),
            }
        }
        resp = self.client.post(
            '/api/v3/billing/webhooks/revenuecat',
            payload,
            format='json',
            HTTP_AUTHORIZATION='shh',
        )
        self.assertEqual(resp.status_code, 200)
        ent = services.resolve_entitlement(self.user)
        self.assertEqual(ent.source, 'revenuecat')
        self.assertEqual(services.manage_via(ent), 'app_store')

    def test_bad_secret_writes_nothing(self):
        resp = self.client.post(
            '/api/v3/billing/webhooks/revenuecat',
            {'event': {'app_user_id': str(self.user.id), 'type': 'INITIAL_PURCHASE'}},
            format='json',
            HTTP_AUTHORIZATION='wrong',
        )
        self.assertEqual(resp.status_code, 400)
        self.assertEqual(Entitlement.objects.count(), 0)

    def test_rc_billing_store_maps_to_web(self):
        payload = {
            'event': {
                'type': 'INITIAL_PURCHASE',
                'app_user_id': f'smb_user_{self.user.id}',
                'store': 'RC_BILLING',
                'expiration_at_ms': int((timezone.now() + timezone.timedelta(days=30)).timestamp() * 1000),
            }
        }
        resp = self.client.post(
            '/api/v3/billing/webhooks/revenuecat',
            payload,
            format='json',
            HTTP_AUTHORIZATION='shh',
        )
        self.assertEqual(resp.status_code, 200)
        ent = services.resolve_entitlement(self.user)
        self.assertEqual(ent.platform, 'web')
        self.assertEqual(services.manage_via(ent), 'web')

    def test_platform_backfill_keeps_app_store_for_blank_platform(self):
        payload = {
            'event': {
                'type': 'INITIAL_PURCHASE',
                'app_user_id': f'smb_user_{self.user.id}',
                'store': '',
                'expiration_at_ms': int((timezone.now() + timezone.timedelta(days=30)).timestamp() * 1000),
            }
        }
        resp = self.client.post(
            '/api/v3/billing/webhooks/revenuecat',
            payload,
            format='json',
            HTTP_AUTHORIZATION='shh',
        )
        self.assertEqual(resp.status_code, 200)
        ent = services.resolve_entitlement(self.user)
        self.assertEqual(ent.platform, '')
        self.assertEqual(services.manage_via(ent), 'app_store')

    def test_smb_user_prefix_app_user_id_creates_entitlement(self):
        payload = {
            'event': {
                'type': 'INITIAL_PURCHASE',
                'app_user_id': f'smb_user_{self.user.id}',
                'store': 'APP_STORE',
                'expiration_at_ms': int((timezone.now() + timezone.timedelta(days=30)).timestamp() * 1000),
            }
        }
        resp = self.client.post(
            '/api/v3/billing/webhooks/revenuecat',
            payload,
            format='json',
            HTTP_AUTHORIZATION='shh',
        )
        self.assertEqual(resp.status_code, 200)
        ent = services.resolve_entitlement(self.user)
        self.assertEqual(ent.source, 'revenuecat')
        self.assertEqual(ent.external_id, f'smb_user_{self.user.id}')

    def test_anonymous_app_user_id_is_ignored(self):
        resp = self.client.post(
            '/api/v3/billing/webhooks/revenuecat',
            {'event': {'app_user_id': '$RCAnonymousID:abc123', 'type': 'INITIAL_PURCHASE'}},
            format='json',
            HTTP_AUTHORIZATION='shh',
        )
        self.assertEqual(resp.status_code, 200)
        self.assertEqual(Entitlement.objects.count(), 0)

    def test_cancellation_marks_entitlement_canceled(self):
        services.reconcile_revenuecat(
            {
                'type': 'INITIAL_PURCHASE',
                'app_user_id': f'smb_user_{self.user.id}',
                'store': 'PLAY_STORE',
            }
        )
        services.reconcile_revenuecat(
            {
                'type': 'CANCELLATION',
                'app_user_id': f'smb_user_{self.user.id}',
                'store': 'PLAY_STORE',
            }
        )
        ent = Entitlement.objects.get(user=self.user, source='revenuecat')
        self.assertEqual(ent.status, 'canceled')


OLD_PUBLIC_CODE = (
    'a1b2c3d4e5f6g7h8i9j0k1l2m3n4o5p6q7r8s9t0u1v2w3x4y5z6'
    'a1b2c3d4e5f6g7h8i9j0k1l2m3n4o5p6q7r8s9t0u1v2w3x4y5z6'
)


class LegacySubscriptionCreationTests(APITestCase):
    """`/api/v1/subscription/verify/` must not hand out Premium.

    The creation code used to be a constant in the repository and in the legacy
    website's JavaScript. Anyone who had read either could post it with any
    e-mail address and get an active subscription.
    """

    def _post(self, **body):
        return self.client.post('/api/v1/subscription/verify/', body, format='json')

    def test_old_public_code_no_longer_creates(self):
        resp = self._post(email='anyone@example.com', create_subscription=OLD_PUBLIC_CODE)
        self.assertEqual(resp.status_code, 200)
        self.assertFalse(resp.data['hasActiveSubscription'])
        self.assertEqual(Subscription.objects.count(), 0)

    def test_old_public_code_does_not_reactivate(self):
        Subscription.objects.create(email='gone@example.com', is_active=False)
        resp = self._post(email='gone@example.com', create_subscription=OLD_PUBLIC_CODE)
        self.assertFalse(resp.data['hasActiveSubscription'])
        self.assertFalse(Subscription.objects.get(email='gone@example.com').is_active)

    @override_settings(LEGACY_SUBSCRIPTION_CREATION_CODE='')
    def test_creation_is_off_when_no_code_is_configured(self):
        for attempt in ('', ' ', 'anything', None, 0, [], {'a': 1}):
            self._post(email='nobody@example.com', create_subscription=attempt)
        self.assertEqual(Subscription.objects.count(), 0)

    @override_settings(LEGACY_SUBSCRIPTION_CREATION_CODE='server-side-secret')
    def test_configured_code_creates(self):
        resp = self._post(email='Paid@Example.com', create_subscription='server-side-secret')
        self.assertTrue(resp.data['hasActiveSubscription'])
        self.assertTrue(Subscription.objects.get(email='paid@example.com').is_active)

    @override_settings(LEGACY_SUBSCRIPTION_CREATION_CODE='server-side-secret')
    def test_wrong_code_does_not_create_when_one_is_configured(self):
        for attempt in (OLD_PUBLIC_CODE, 'server-side-secre', 'server-side-secret ', 'x'):
            self._post(email='nobody@example.com', create_subscription=attempt)
        self.assertEqual(Subscription.objects.count(), 0)

    def test_existing_subscription_still_verifies(self):
        Subscription.objects.create(email='old@example.com', is_active=True)
        self.assertTrue(self._post(email='old@example.com').data['hasActiveSubscription'])


class RevenueCatAccessWindowTests(APITestCase):
    """Access ends on EXPIRATION, and only there (RevenueCat event flows)."""

    def setUp(self):
        self.user = User.objects.create_user(username='w@x.com', email='w@x.com', password='x')
        self.app_user_id = f'smb_user_{self.user.id}'

    def _ms(self, **delta):
        return int((timezone.now() + timezone.timedelta(**delta)).timestamp() * 1000)

    def _event(self, event_type, **extra):
        return services.reconcile_revenuecat({
            'type': event_type,
            'app_user_id': self.app_user_id,
            'store': 'APP_STORE',
            **extra,
        })

    def _buy(self, **delta):
        return self._event('INITIAL_PURCHASE', expiration_at_ms=self._ms(**(delta or {'days': 30})))

    def test_cancellation_keeps_premium_until_the_paid_period_ends(self):
        self._buy()
        end = self._ms(days=20)
        self._event('CANCELLATION', cancel_reason='UNSUBSCRIBE', expiration_at_ms=end)

        entitlement = services.resolve_entitlement(self.user)
        self.assertIsNotNone(entitlement)
        self.assertEqual(entitlement.status, 'canceled')

        self.client.force_authenticate(self.user)
        data = self.client.get('/api/v3/billing/entitlement').data
        self.assertEqual(data['tier'], 'premium')
        self.assertEqual(data['status'], 'canceled')
        self.assertIsNotNone(data['currentPeriodEnd'])

    def test_cancellation_without_a_date_keeps_the_period_already_known(self):
        self._buy(days=12)
        self._event('CANCELLATION', cancel_reason='UNSUBSCRIBE')
        entitlement = services.resolve_entitlement(self.user)
        self.assertIsNotNone(entitlement)
        self.assertGreater(entitlement.current_period_end, timezone.now())

    def test_canceled_premium_ends_with_the_paid_period(self):
        self._buy()
        self._event('CANCELLATION', cancel_reason='UNSUBSCRIBE', expiration_at_ms=self._ms(days=-1))
        self.assertIsNone(services.resolve_entitlement(self.user))

    def test_refund_ends_premium_at_once(self):
        self._buy()
        self._event(
            'CANCELLATION', cancel_reason='CUSTOMER_SUPPORT', expiration_at_ms=self._ms(days=20),
        )
        self.assertIsNone(services.resolve_entitlement(self.user))

    def test_expiration_ends_premium(self):
        self._buy()
        self._event('EXPIRATION', expiration_at_ms=self._ms(minutes=-1))
        self.assertIsNone(services.resolve_entitlement(self.user))
        self.assertEqual(
            Entitlement.objects.get(user=self.user, source='revenuecat').status, 'expired',
        )

    def test_uncancellation_restores_a_renewing_subscription(self):
        self._buy()
        self._event('CANCELLATION', cancel_reason='UNSUBSCRIBE', expiration_at_ms=self._ms(days=20))
        self._event('UNCANCELLATION', expiration_at_ms=self._ms(days=20))
        self.assertEqual(services.resolve_entitlement(self.user).status, 'active')

    def test_renewal_after_cancellation_reactivates(self):
        self._buy(days=1)
        self._event('CANCELLATION', cancel_reason='UNSUBSCRIBE', expiration_at_ms=self._ms(days=1))
        self._event('RENEWAL', expiration_at_ms=self._ms(days=31))
        entitlement = services.resolve_entitlement(self.user)
        self.assertEqual(entitlement.status, 'active')
        self.assertGreater(
            entitlement.current_period_end, timezone.now() + timezone.timedelta(days=30),
        )

    def test_billing_issue_does_not_end_premium(self):
        self._buy(days=3)
        self._event(
            'BILLING_ISSUE',
            expiration_at_ms=self._ms(days=3),
            grace_period_expiration_at_ms=None,
        )
        self.assertEqual(services.resolve_entitlement(self.user).status, 'active')

    def test_billing_issue_extends_access_to_the_end_of_the_grace_period(self):
        self._buy(minutes=-5)  # the paid period has just lapsed
        self.assertIsNone(services.resolve_entitlement(self.user))
        self._event(
            'BILLING_ISSUE',
            expiration_at_ms=self._ms(minutes=-5),
            grace_period_expiration_at_ms=self._ms(days=6),
        )
        entitlement = services.resolve_entitlement(self.user)
        self.assertIsNotNone(entitlement)
        self.assertGreater(
            entitlement.current_period_end, timezone.now() + timezone.timedelta(days=5),
        )

    def test_billing_issue_never_shortens_the_period(self):
        self._buy(days=10)
        self._event('BILLING_ISSUE', grace_period_expiration_at_ms=self._ms(days=2))
        self.assertGreater(
            services.resolve_entitlement(self.user).current_period_end,
            timezone.now() + timezone.timedelta(days=9),
        )

    def test_pause_does_not_end_premium(self):
        self._buy()
        self._event('SUBSCRIPTION_PAUSED', expiration_at_ms=self._ms(days=30))
        self.assertEqual(services.resolve_entitlement(self.user).status, 'active')

    def test_product_change_leaves_the_current_period_alone(self):
        self._buy(days=10)
        before = services.resolve_entitlement(self.user).current_period_end
        self._event('PRODUCT_CHANGE', expiration_at_ms=self._ms(days=400))
        self.assertEqual(services.resolve_entitlement(self.user).current_period_end, before)

    def test_events_that_say_nothing_about_access_grant_nothing(self):
        for event_type in (
            'TEST', 'TRANSFER', 'INVOICE_ISSUANCE', 'EXPERIMENT_ENROLLMENT',
            'VIRTUAL_CURRENCY_TRANSACTION', 'SOMETHING_NEW', '',
        ):
            self._event(event_type)
        self.assertEqual(Entitlement.objects.count(), 0)
        self.assertIsNone(services.resolve_entitlement(self.user))

    def test_non_revoking_event_for_an_unknown_subscription_grants_nothing(self):
        for event_type in ('BILLING_ISSUE', 'SUBSCRIPTION_PAUSED', 'PRODUCT_CHANGE'):
            self._event(event_type, grace_period_expiration_at_ms=self._ms(days=6))
        self.assertEqual(Entitlement.objects.count(), 0)

    def test_unknown_event_does_not_touch_an_existing_subscription(self):
        self._buy(days=10)
        before = Entitlement.objects.get(user=self.user, source='revenuecat')
        self._event('EXPERIMENT_ENROLLMENT')
        after = Entitlement.objects.get(user=self.user, source='revenuecat')
        self.assertEqual((after.status, after.current_period_end),
                         (before.status, before.current_period_end))

    def test_event_without_a_store_keeps_the_known_platform(self):
        self._buy()
        services.reconcile_revenuecat({
            'type': 'RENEWAL',
            'app_user_id': self.app_user_id,
            'expiration_at_ms': self._ms(days=60),
        })
        self.assertEqual(
            Entitlement.objects.get(user=self.user, source='revenuecat').platform, 'ios',
        )

    def test_a_renewing_subscription_outranks_an_ending_one(self):
        Entitlement.objects.create(
            user=self.user, source='stripe', tier='premium', status='canceled',
            current_period_end=timezone.now() + timezone.timedelta(days=5),
        )
        self._buy()
        self.assertEqual(services.resolve_entitlement(self.user).source, 'revenuecat')

    def test_revoked_manual_grant_stays_revoked(self):
        Entitlement.objects.create(
            user=self.user, source='manual', tier='premium', status='canceled',
        )
        self.assertIsNone(services.resolve_entitlement(self.user))
