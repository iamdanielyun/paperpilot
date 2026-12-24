"""Request helpers shared by the API views."""

from __future__ import annotations

from django.contrib.auth.models import User
from rest_framework.request import Request


def current_user(request: Request) -> User:
    """The authenticated user.

    Every view here sets ``permission_classes = [IsAuthenticated]``, so DRF
    has already rejected anonymous requests before a handler runs. This states
    that for the type checker instead of widening every queryset filter to
    accept ``AnonymousUser``.
    """
    user = request.user
    assert user.is_authenticated, "view is not behind IsAuthenticated"
    # The project uses Django's default user model; this annotation has to
    # change with AUTH_USER_MODEL if that ever stops being true.
    assert isinstance(user, User)
    return user
