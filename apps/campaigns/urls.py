"""URLs of the campaigns app: /api/campaigns/v1/..."""

from django.urls import URLPattern, URLResolver, include, path
from rest_framework.routers import DefaultRouter

from apps.campaigns.views import CampaignViewSet, SavedCampaignViewSet

router: DefaultRouter = DefaultRouter(trailing_slash=False)
router.register(prefix="campaigns", viewset=CampaignViewSet, basename="campaign")
router.register(prefix="saved", viewset=SavedCampaignViewSet, basename="saved")

urlpatterns: list[URLPattern | URLResolver] = [
    path("v1/", include(router.urls)),
]
