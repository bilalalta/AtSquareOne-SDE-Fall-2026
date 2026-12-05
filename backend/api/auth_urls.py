from django.urls import path

from .account_email_views import AccountEmailActionView, AccountEmailView, ConfirmEmailView
from .auth_views import (
    CsrfCookieView,
    CurrentUserView,
    LoginView,
    LogoutView,
    RefreshView,
    RegisterView,
)
from .password_recovery_views import ResetConfirmView, ResetLinkView, ResetRequestView
from .notification_preferences import NotificationPreferencesView
from .timezone_views import (
    ReminderSchedulePreviewView,
    TimezoneCatalogView,
    TimezoneChangePreviewView,
    TimezoneChangeView,
    TimezoneInitializeView,
    TimezoneStateView,
)


urlpatterns = [
    path('csrf/', CsrfCookieView.as_view(), name='auth-csrf'),
    path('register/', RegisterView.as_view(), name='auth-register'),
    path('login/', LoginView.as_view(), name='auth-login'),
    path('refresh/', RefreshView.as_view(), name='auth-refresh'),
    path('logout/', LogoutView.as_view(), name='auth-logout'),
    path('me/', CurrentUserView.as_view(), name='auth-me'),
    path('email/', AccountEmailView.as_view(), name='auth-email'),
    path('email/add/', AccountEmailActionView.as_view(operation='add'), name='auth-email-add'),
    path('email/change/', AccountEmailActionView.as_view(operation='change'), name='auth-email-change'),
    path('email/resend/', AccountEmailActionView.as_view(operation='resend'), name='auth-email-resend'),
    path('email/cancel/', AccountEmailActionView.as_view(operation='cancel'), name='auth-email-cancel'),
    path('email/remove/', AccountEmailActionView.as_view(operation='remove'), name='auth-email-remove'),
    path('email/verify/', ConfirmEmailView.as_view(), name='auth-email-verify'),
    path('notification-preferences/', NotificationPreferencesView.as_view(), name='auth-notification-preferences'),
    path('timezone/', TimezoneStateView.as_view(), name='auth-timezone'),
    path('timezones/', TimezoneCatalogView.as_view(), name='auth-timezone-catalog'),
    path('timezone/initialize/', TimezoneInitializeView.as_view(), name='auth-timezone-initialize'),
    path('timezone/change-preview/', TimezoneChangePreviewView.as_view(), name='auth-timezone-change-preview'),
    path('timezone/change/', TimezoneChangeView.as_view(), name='auth-timezone-change'),
    path('timezone/reminder-preview/', ReminderSchedulePreviewView.as_view(), name='auth-reminder-schedule-preview'),
    path('password-reset/request/', ResetRequestView.as_view(), name='auth-password-reset-request'),
    path('password-reset/validate/', ResetLinkView.as_view(), name='auth-password-reset-validate'),
    path('password-reset/confirm/', ResetConfirmView.as_view(), name='auth-password-reset-confirm'),
]
