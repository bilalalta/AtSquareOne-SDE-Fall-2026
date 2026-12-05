from django.conf import settings
from django.utils.decorators import method_decorator
from django.views.decorators.cache import never_cache
from django.views.decorators.debug import sensitive_variables
from rest_framework import serializers
from rest_framework.exceptions import AuthenticationFailed
from rest_framework.permissions import AllowAny
from rest_framework.response import Response
from rest_framework_simplejwt.authentication import JWTAuthentication
from rest_framework_simplejwt.exceptions import TokenError
from rest_framework_simplejwt.tokens import RefreshToken

from .account_email import charge_limit
from .account_email_views import AddressInput
from .auth_views import CsrfProtectedAPIView, delete_refresh_cookie
from .password_recovery import ATTEMPT_WINDOW, check_reset, confirm_reset, request_reset


class ResetCredential(serializers.Serializer):
    request = serializers.UUIDField(source='selector', write_only=True)
    token = serializers.RegexField(r'\A[0-9a-z]{1,13}-[a-f0-9]{32}\Z', trim_whitespace=False, write_only=True)


def reset_result(result):
    return Response(
        {'result': result},
        status={'valid': 200, 'reset': 200, 'expired': 410, 'unavailable': 400}[result],
    )


@sensitive_variables('raw_cookie')
def browser_user_ids(request):
    """Recognize active access or cookie sessions without requiring either."""
    authentication = JWTAuthentication()
    users = set()
    try:
        bearer = authentication.authenticate(request)
        if bearer:
            users.add(bearer[0].pk)
    except AuthenticationFailed:
        pass  # Stale credentials must not prevent recovery.

    raw_cookie = request.COOKIES.get(settings.AUTH_REFRESH_COOKIE_NAME)
    if raw_cookie:
        try:
            users.add(authentication.get_user(RefreshToken(raw_cookie)).pk)
        except (AuthenticationFailed, TokenError):
            pass
    return users


@method_decorator(never_cache, name='dispatch')
class PublicRecoveryView(CsrfProtectedAPIView):
    authentication_classes = []
    permission_classes = [AllowAny]


class ResetRequestView(PublicRecoveryView):
    def post(self, request):
        serializer = AddressInput(data=request.data)
        serializer.is_valid(raise_exception=True)
        request_reset(serializer.validated_data['email'], request.META.get('REMOTE_ADDR', ''))
        return Response({'result': 'received'})


class ResetLinkView(PublicRecoveryView):
    def post(self, request):
        charge_limit('recovery-check-source', request.META.get('REMOTE_ADDR', ''),
                     maximum=60, window=ATTEMPT_WINDOW)
        credential = ResetCredential(data=request.data)
        if not credential.is_valid():
            return reset_result('unavailable')
        users = browser_user_ids(request)
        if len(users) > 1:
            return reset_result('unavailable')
        return reset_result(check_reset(**credential.validated_data, signed_in_user_id=next(iter(users), None)))


class ResetConfirmView(PublicRecoveryView):
    @sensitive_variables('credential')
    def post(self, request):
        charge_limit('recovery-confirm-source', request.META.get('REMOTE_ADDR', ''),
                     maximum=30, window=ATTEMPT_WINDOW)
        credential = ResetCredential(data=request.data)
        if not credential.is_valid():
            return reset_result('unavailable')
        users = browser_user_ids(request)
        if len(users) > 1:
            return reset_result('unavailable')
        result = confirm_reset(
            **credential.validated_data, password_data=request.data,
            signed_in_user_id=next(iter(users), None),
        )
        response = reset_result(result)
        if result == 'reset':
            delete_refresh_cookie(response)
        return response
