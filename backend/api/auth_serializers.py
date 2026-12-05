from django.contrib.auth.models import User
from django.contrib.auth.password_validation import validate_password
from django.contrib.auth.validators import UnicodeUsernameValidator
from django.core.exceptions import ValidationError as DjangoValidationError
from django.db import IntegrityError, transaction
from rest_framework import serializers
from rest_framework.exceptions import AuthenticationFailed
from rest_framework.validators import UniqueValidator
from rest_framework_simplejwt.authentication import JWTAuthentication
from rest_framework_simplejwt.exceptions import InvalidToken
from rest_framework_simplejwt.serializers import TokenObtainPairSerializer, TokenRefreshSerializer
from rest_framework_simplejwt.settings import api_settings


from .models import AccountEmail, NotificationPreferences


class NormalizedEmailField(serializers.EmailField):
    def to_internal_value(self, data):
        return super().to_internal_value(data).lower()


class UserIdentitySerializer(serializers.ModelSerializer):
    class Meta:
        model = User
        fields = ['id', 'username', 'is_staff']
        read_only_fields = fields


class RegisterSerializer(serializers.Serializer):
    email = NormalizedEmailField(max_length=254, required=False, allow_blank=True, write_only=True)

    username = serializers.CharField(
        max_length=User._meta.get_field('username').max_length,
        validators=[
            UnicodeUsernameValidator(),
            UniqueValidator(
                queryset=User.objects.all(),
                message='A user with that username already exists.',
            ),
        ],
    )
    password = serializers.CharField(
        write_only=True,
        trim_whitespace=False,
        style={'input_type': 'password'},
    )
    password_confirm = serializers.CharField(
        write_only=True,
        trim_whitespace=False,
        style={'input_type': 'password'},
    )

    def validate(self, attrs):
        if attrs['password'] != attrs['password_confirm']:
            raise serializers.ValidationError({
                'password_confirm': 'Passwords do not match.'
            })

        candidate = User(username=attrs['username'], email=attrs.get('email', ''))
        try:
            validate_password(attrs['password'], user=candidate)
        except DjangoValidationError as exc:
            raise serializers.ValidationError({
                'password': list(exc.messages)
            }) from exc

        return attrs

    def create(self, validated_data):
        validated_data.pop('password_confirm')
        email = validated_data.pop('email', '')
        try:
            with transaction.atomic():
                user = User.objects.create_user(**validated_data)
                NotificationPreferences.for_user(user)
                if email:
                    AccountEmail.objects.create(user=user, pending_email=email)
                return user
        except IntegrityError as exc:
            raise serializers.ValidationError({
                'username': 'A user with that username already exists.'
            }) from exc


class CookieTokenObtainPairSerializer(TokenObtainPairSerializer):
    default_error_messages = {
        'no_active_account': 'Invalid username or password.',
    }

    @transaction.atomic
    def validate(self, attrs):
        # Authenticate under the same lock as reset, including any password
        # hash upgrade performed by Django's authentication backend.
        if not User.objects.select_for_update().filter(username=attrs['username']).exists():
            # Match ModelBackend's dummy password hash for unknown usernames.
            User().set_password(attrs['password'])
            raise AuthenticationFailed(self.error_messages['no_active_account'])
        return super().validate(attrs)


class CookieTokenRefreshSerializer(TokenRefreshSerializer):
    @transaction.atomic
    def validate(self, attrs):
        token = self.token_class(attrs['refresh'])
        lookup = {api_settings.USER_ID_FIELD: token.get(api_settings.USER_ID_CLAIM)}
        if not User.objects.select_for_update().filter(**lookup).exists():
            raise InvalidToken('Refresh token is invalid or expired.')
        # SimpleJWT 5.3.1 checks the password claim for access but not refresh.
        JWTAuthentication().get_user(token)
        # Recheck the blacklist under lock before rotating.
        return super().validate(attrs)
