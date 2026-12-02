"""URLs for users app"""

from django.urls import URLPattern, URLResolver, include, path
from rest_framework.routers import DefaultRouter

from apps.users.views import AuthViewSet

router: DefaultRouter = DefaultRouter(trailing_slash=False)
router.register(prefix="auth", viewset=AuthViewSet, basename="auth")

urlpatterns: list[URLPattern | URLResolver] = [
    path("v1/", include(router.urls)),
]
