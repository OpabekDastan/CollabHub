"""URLs of the collaborations app: /api/collaborations/v1/..."""

from django.urls import URLPattern, URLResolver, include, path
from rest_framework.routers import DefaultRouter

from apps.collaborations.views import CollaborationViewSet

router: DefaultRouter = DefaultRouter(trailing_slash=False)
router.register("collaborations", CollaborationViewSet, basename="collaboration")

urlpatterns: list[URLPattern | URLResolver] = [
    path("v1/", include(router.urls)),
]
