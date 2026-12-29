"""Billing services: legacy subscription verify + unified entitlement resolution."""

from __future__ import annotations

import datetime as _dt
import hmac
import logging

from django.conf import settings
from django.contrib.auth import get_user_model
from django.utils import timezone

from billing.models import Entitlement, Subscription

logger = logging.getLogger(__name__)
User = get_user_model()

# Must match the Expo client's `REVENUECAT_APP_USER_ID_PREFIX` in lib/revenuecat.ts.
REVENUECAT_APP_USER_ID_PREFIX = 'smb_user_'

# Higher wins when a user holds multiple active entitlements.
_SOURCE_PRIORITY = {
    Entitlement.SOURCE_STRIPE: 3,
    Entitlement.SOURCE_REVENUECAT: 3,
    Entitlement.SOURCE_MANUAL: 2,
    Entitlement.SOURCE_LEGACY: 1,
}


def normalize_email(email: str) -> str:
    return (email or '').strip().lower()


def _creation_code_matches(provided: str | None) -> bool:
    """Whether `provided` is the server-side secret that may create a subscription.

    The code used to be a constant in this file, and the same constant shipped
    in the legacy website's JavaScript, so anyone who read either could grant
    Premium to any e-mail address. It now comes from the environment
    (`LEGACY_SUBSCRIPTION_CREATION_CODE`) and creation is OFF while that is
    unset, which is the default: the checkout that called this was retired with
    the legacy website, and nothing shipped today sends a code.
    """
    expected = getattr(settings, 'LEGACY_SUBSCRIPTION_CREATION_CODE', '') or ''
    if not expected or not isinstance(provided, str) or not provided:
        return False
    return hmac.compare_digest(provided.encode('utf-8'), expected.encode('utf-8'))


def verify_subscription(
    *,
    email: str,
    create_subscription_code: str | None = None,
) -> dict:
    email = normalize_email(email)
    if create_subscription_code:
        if _creation_code_matches(create_subscription_code):
            subscription, created = Subscription.objects.get_or_create(
                email=email,
                defaults={'is_active': True, 'verification_count': 0},
            )
            if not created and not subscription.is_active:
                subscription.is_active = True
                subscription.save(update_fields=['is_active', 'updated_at'])
            if created:
                logger.info('Created subscription for %s', email)
        else:
            logger.warning('Refused a subscription creation attempt for %s', email)

    subscription = Subscription.objects.filter(email__iexact=email).first()
    if subscription:
        subscription.verification_count += 1
        subscription.save(update_fields=['verification_count', 'updated_at'])

    active = Subscription.objects.filter(email__iexact=email, is_active=True).exists()
    if active:
        return {
            'hasActiveSubscription': True,
            'subscriptionType': 'premium',
            'expiresAt': None,
            'features': ['ad_removal', 'priority_support'],
            'message': None,
        }
    return {
        'hasActiveSubscription': False,
        'subscriptionType': None,
        'expiresAt': None,
        'features': [],
        'message': 'No active subscription found for this email',
    }


def ensure_legacy_entitlement(user) -> Entitlement | None:
    """Honor an active legacy email subscription as a revocable entitlement.

    Idempotent: safe to call on every register/login/social event.
    """
    email = normalize_email(getattr(user, 'email', ''))
    if not email:
        return None

    legacy_active = Subscription.objects.filter(email__iexact=email, is_active=True).exists()
    entitlement = Entitlement.objects.filter(user=user, source=Entitlement.SOURCE_LEGACY).first()

    if legacy_active:
        if entitlement is None:
            entitlement = Entitlement.objects.create(
                user=user,
                email=email,
                source=Entitlement.SOURCE_LEGACY,
                tier=Entitlement.TIER_PREMIUM,
                status=Entitlement.STATUS_ACTIVE,
            )
        elif entitlement.status != Entitlement.STATUS_ACTIVE or entitlement.tier != Entitlement.TIER_PREMIUM:
            entitlement.status = Entitlement.STATUS_ACTIVE
            entitlement.tier = Entitlement.TIER_PREMIUM
            entitlement.save(update_fields=['status', 'tier', 'updated_at'])
        return entitlement

    # Legacy access withdrawn: expire a previously-honored entitlement.
    if entitlement and entitlement.status == Entitlement.STATUS_ACTIVE:
        entitlement.status = Entitlement.STATUS_EXPIRED
        entitlement.save(update_fields=['status', 'updated_at'])
    return None


def _grants_access(entitlement: Entitlement, now) -> bool:
    """Whether this row is Premium right now.

    An ACTIVE row counts until its period ends, or for ever when it has no end
    (legacy and manual grants). A CANCELED row is a subscription that will not
    renew: the customer has paid up to `current_period_end` and keeps Premium
    until then. Without a known end there is nothing paid-for left to honour,
    which is also how a manual grant is revoked.
    """
    end = entitlement.current_period_end
    if entitlement.status == Entitlement.STATUS_ACTIVE:
        return end is None or end > now
    if entitlement.status == Entitlement.STATUS_CANCELED:
        return end is not None and end > now
    return False


def resolve_entitlement(user) -> Entitlement | None:
    """Return the highest-priority premium entitlement that grants access now."""
    if user is None or not getattr(user, 'is_authenticated', False):
        return None
    now = timezone.now()
    candidates = [
        e
        for e in Entitlement.objects.filter(
            user=user,
            status__in=[Entitlement.STATUS_ACTIVE, Entitlement.STATUS_CANCELED],
            tier=Entitlement.TIER_PREMIUM,
        )
        if _grants_access(e, now)
    ]
    if not candidates:
        return None
    # At equal source priority, a renewing subscription beats one that is ending.
    return max(
        candidates,
        key=lambda e: (
            _SOURCE_PRIORITY.get(e.source, 0),
            e.status == Entitlement.STATUS_ACTIVE,
        ),
    )


def manage_via(entitlement: Entitlement | None) -> str:
    """Where the user manages/cancels this subscription."""
    if entitlement is None:
        return 'none'
    if entitlement.source == Entitlement.SOURCE_STRIPE:
        return 'stripe'
    if entitlement.source == Entitlement.SOURCE_REVENUECAT:
        if entitlement.platform == 'android':
            return 'play_store'
        if entitlement.platform == 'web':
            return 'web'
        return 'app_store'
    return 'none'  # legacy_email / manual are managed by us, not a store


def entitlement_response(user) -> dict:
    """The /api/v3/billing/entitlement payload (always well-formed, never errors)."""
    entitlement = resolve_entitlement(user)
    if entitlement is None:
        return {
            'tier': Entitlement.TIER_FREE,
            'source': None,
            'status': None,
            'currentPeriodEnd': None,
            'features': [],
            'manageVia': 'none',
        }
    return {
        'tier': entitlement.tier,
        'source': entitlement.source,
        'status': entitlement.status,
        'currentPeriodEnd': (
            entitlement.current_period_end.isoformat() if entitlement.current_period_end else None
        ),
        'features': entitlement.features or [],
        'manageVia': manage_via(entitlement),
    }


def _datetime_from_ms(ms) -> _dt.datetime | None:
    if not ms:
        return None
    try:
        return _dt.datetime.fromtimestamp(int(ms) / 1000, tz=_dt.timezone.utc)
    except (TypeError, ValueError):
        return None


def resolve_user_from_revenuecat_app_user_id(app_user_id: str | None):
    """Map a RevenueCat app_user_id to a Django user."""
    if not app_user_id:
        return None

    raw = str(app_user_id)
    if raw.startswith('$RCAnonymousID:'):
        return None

    if raw.startswith(REVENUECAT_APP_USER_ID_PREFIX):
        suffix = raw[len(REVENUECAT_APP_USER_ID_PREFIX) :]
        if suffix.isdigit():
            return User.objects.filter(pk=int(suffix)).first()

    if raw.isdigit():
        return User.objects.filter(pk=int(raw)).first()

    return (
        User.objects.filter(username__iexact=raw).first()
        or User.objects.filter(email__iexact=raw).first()
    )


# What each RevenueCat webhook event means for access. Source: RevenueCat's
# "Event types and fields" and "Event flows" documentation.
#
# Access ends on EXPIRATION, and only there. A CANCELLATION is the customer
# switching auto-renew off: "at the end of the billing cycle, an EXPIRATION
# webhook is sent and entitlements are revoked". BILLING_ISSUE "doesn't mean
# the subscription has expired", and for SUBSCRIPTION_PAUSED the instruction is
# "don't revoke access on this event". PRODUCT_CHANGE "doesn't mean the new
# subscription is in effect immediately"; the RENEWAL or INITIAL_PURCHASE sent
# with it carries the real dates.
_RC_GRANTING_EVENTS = frozenset({
    'INITIAL_PURCHASE',
    'RENEWAL',
    'UNCANCELLATION',
    'NON_RENEWING_PURCHASE',
    'SUBSCRIPTION_EXTENDED',
    'REFUND_REVERSED',
    'TEMPORARY_ENTITLEMENT_GRANT',
})
_RC_NON_REVOKING_EVENTS = frozenset({
    'BILLING_ISSUE',
    'SUBSCRIPTION_PAUSED',
    'PRODUCT_CHANGE',
})


def reconcile_revenuecat(event: dict) -> Entitlement | None:
    """Reconcile a RevenueCat webhook event into an Entitlement (future-IAP seam).

    Expects the client to set RevenueCat ``app_user_id`` to ``smb_user_<id>`` for
    signed-in users. Unknown users are ignored.
    """
    app_user_id = event.get('app_user_id') or event.get('original_app_user_id')
    user = resolve_user_from_revenuecat_app_user_id(app_user_id)
    if user is None:
        if app_user_id and not str(app_user_id).startswith('$RCAnonymousID:'):
            logger.warning('RevenueCat event for unknown app_user_id=%s', app_user_id)
        else:
            logger.debug('RevenueCat event for anonymous app_user_id=%s', app_user_id)
        return None

    store = (event.get('store') or '').upper()
    # RC_BILLING is RevenueCat Web Billing; STRIPE/PADDLE cover a directly-connected
    # web checkout. All three are web purchases as far as entitlement management goes.
    if store == 'PLAY_STORE':
        platform = 'android'
    elif store == 'APP_STORE':
        platform = 'ios'
    elif store in {'RC_BILLING', 'STRIPE', 'PADDLE'}:
        platform = 'web'
    else:
        platform = ''

    event_type = (event.get('type') or '').upper()
    expires_at = _datetime_from_ms(event.get('expiration_at_ms'))
    existing = Entitlement.objects.filter(
        user=user, source=Entitlement.SOURCE_REVENUECAT,
    ).first()

    if event_type in _RC_GRANTING_EVENTS:
        status_value = Entitlement.STATUS_ACTIVE
        period_end = expires_at
    elif event_type == 'EXPIRATION':
        status_value = Entitlement.STATUS_EXPIRED
        period_end = expires_at or (existing.current_period_end if existing else None)
    elif event_type == 'CANCELLATION':
        if (event.get('cancel_reason') or '').upper() == 'CUSTOMER_SUPPORT':
            # A refund: the money went back, so the access goes with it.
            status_value = Entitlement.STATUS_EXPIRED
        else:
            # Auto-renew was switched off. The period already paid for stands,
            # and `resolve_entitlement` honours it until `current_period_end`.
            status_value = Entitlement.STATUS_CANCELED
        period_end = expires_at or (existing.current_period_end if existing else None)
    elif event_type in _RC_NON_REVOKING_EVENTS:
        # RevenueCat: none of these ends access; only EXPIRATION does.
        if existing is None:
            return None
        grace_end = _datetime_from_ms(event.get('grace_period_expiration_at_ms'))
        if grace_end and (
            existing.current_period_end is None or grace_end > existing.current_period_end
        ):
            # The store is retrying the charge and the customer keeps access
            # until the grace period runs out.
            existing.current_period_end = grace_end
            existing.save(update_fields=['current_period_end', 'updated_at'])
        return existing
    else:
        # TEST, TRANSFER, INVOICE_ISSUANCE, EXPERIMENT_ENROLLMENT, anything new.
        # These say nothing about access, and treating an unknown event as a
        # purchase handed out Premium with no end date.
        logger.info('Ignoring RevenueCat event type=%s for user=%s', event_type, user.pk)
        return existing

    defaults = {
        'email': normalize_email(user.email),
        'tier': Entitlement.TIER_PREMIUM,
        'status': status_value,
        'external_id': str(app_user_id),
        'current_period_end': period_end,
    }
    if platform or existing is None:
        # An event without a store must not blank a platform already known.
        defaults['platform'] = platform
    entitlement, _ = Entitlement.objects.update_or_create(
        user=user,
        source=Entitlement.SOURCE_REVENUECAT,
        defaults=defaults,
    )
    return entitlement
