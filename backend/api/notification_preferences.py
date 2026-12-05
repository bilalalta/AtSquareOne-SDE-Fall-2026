from django.db import transaction
from django.utils import timezone
from django.utils.decorators import method_decorator
from django.views.decorators.cache import never_cache
from rest_framework import serializers
from rest_framework.parsers import JSONParser
from rest_framework.permissions import IsAuthenticated
from rest_framework.response import Response
from rest_framework.views import APIView

from .models import NotificationPreferences


class NotificationPreferencesSerializer(serializers.ModelSerializer):
    class Meta:
        model = NotificationPreferences
        fields = ('resume_upload_confirmation_emails', 'application_reminder_emails')

    def to_internal_value(self, data):
        if isinstance(data, dict):
            errors = {
                key: 'Unknown preference.' if key not in self.fields else 'Use a JSON boolean.'
                for key, value in data.items()
                if key not in self.fields or not isinstance(value, bool)
            }
            if errors:
                raise serializers.ValidationError(errors)
        return super().to_internal_value(data)


@method_decorator(never_cache, name='dispatch')
class NotificationPreferencesView(APIView):
    permission_classes = [IsAuthenticated]
    parser_classes = [JSONParser]

    def get(self, request):
        preferences = NotificationPreferences.for_user(request.user)
        return Response(NotificationPreferencesSerializer(preferences).data)

    def patch(self, request):
        serializer = NotificationPreferencesSerializer(data=request.data, partial=True)
        serializer.is_valid(raise_exception=True)

        preferences = NotificationPreferences.for_user(request.user)
        with transaction.atomic():
            preferences = NotificationPreferences.objects.select_for_update().get(pk=preferences.pk)
            changes = {
                field: value for field, value in serializer.validated_data.items()
                if getattr(preferences, field) != value
            }
            if changes.get('application_reminder_emails') is True:
                changes['application_reminder_emails_enabled_at'] = timezone.now()
            if changes:
                for field, value in changes.items():
                    setattr(preferences, field, value)
                preferences.save(update_fields=changes.keys())
            return Response(NotificationPreferencesSerializer(preferences).data)
