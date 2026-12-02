"""URLs for deliverables app"""

from django.urls import URLPattern, URLResolver, include, path
from rest_framework.routers import DefaultRouter

from apps.deliverables.views import DeliverableViewSet, ReviewViewSet, SnapshotViewSet

router = DefaultRouter(trailing_slash=False)
router.register(
    prefix="deliverables", viewset=DeliverableViewSet, basename="deliverable"
)
router.register(prefix="reviews", viewset=ReviewViewSet, basename="review")
router.register(prefix="snapshots", viewset=SnapshotViewSet, basename="snapshot")

urlpatterns: list[URLPattern | URLResolver] = [path("v1/", include(router.urls))]
