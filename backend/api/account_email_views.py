from datetime import timedelta

from django.utils.decorators import method_decorator
from django.views.decorators.cache import never_cache
from rest_framework import serializers
from rest_framework.permissions import AllowAny, IsAuthenticated
from rest_framework.response import Response
from rest_framework.views import APIView

from .account_email import (
    cancel_verification,
    charge_limit,
    confirm_verification,
    remove_email,
    request_verification,
)
from .auth_serializers import NormalizedEmailField
from .models import AccountEmail


class AddressInput(serializers.Serializer):
    email = NormalizedEmailField(max_length=254)


class PasswordInput(serializers.Serializer):
    password = serializers.CharField(trim_whitespace=False, max_length=4096, write_only=True)


class ChangeInput(AddressInput, PasswordInput):
    pass


class VerificationInput(serializers.Serializer):
    token = serializers.RegexField(r'\A[A-Za-z0-9_-]{43}\Z', trim_whitespace=False, max_length=43)


def email_state(user_id):
    account = AccountEmail.objects.filter(user_id=user_id).first()
    return {
        'verified_email': account.verified_email if account else None,
        'pending_email': (account.pending_email or None) if account else None,
    }


@method_decorator(never_cache, name='dispatch')
class AccountEmailView(APIView):
    permission_classes = [IsAuthenticated]

    def get(self, request):
        return Response(email_state(request.user.pk))


class AccountEmailActionView(APIView):
    permission_classes = [IsAuthenticated]
    operation = None

    def post(self, request):
        user_id = request.user.pk
        source = request.META.get('REMOTE_ADDR', '')
        send_result = None
        if self.operation in ('change', 'remove'):
            window = timedelta(minutes=15)
            charge_limit('password-source', source, maximum=50, window=window)
            charge_limit('password-account', user_id, maximum=10, window=window)

        if self.operation == 'cancel':
            canceled = cancel_verification(user_id)
            return Response({**email_state(user_id), 'canceled': canceled})
        elif self.operation == 'remove':
            serializer = PasswordInput(data=request.data)
            serializer.is_valid(raise_exception=True)
            remove_email(user_id, serializer.validated_data['password'])
        else:
            data = {}
            if self.operation in ('add', 'change'):
                serializer_class = ChangeInput if self.operation == 'change' else AddressInput
                serializer = serializer_class(data=request.data)
                serializer.is_valid(raise_exception=True)
                data = serializer.validated_data
            send_result = request_verification(user_id, source, operation=self.operation, **data)

        state = email_state(user_id)
        if send_result is not None:
            state['delivery'] = send_result
        return Response(state)


class ConfirmEmailView(APIView):
    permission_classes = [AllowAny]

    def post(self, request):
        charge_limit('confirm-source', request.META.get('REMOTE_ADDR', ''),
                     maximum=60, window=timedelta(minutes=15))
        serializer = VerificationInput(data=request.data)
        if not serializer.is_valid():
            return Response({'result': 'unavailable'}, status=400)
        result = confirm_verification(
            serializer.validated_data['token'],
            signed_in_user_id=request.user.pk if request.user.is_authenticated else None,
        )
        status = {'verified': 200, 'expired': 410, 'unavailable': 400}[result]
        return Response({'result': result}, status=status)
