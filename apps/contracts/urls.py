"""URLs of the contracts app: /api/contracts/v1/..."""

from django.urls import URLPattern, URLResolver, include, path
from rest_framework.routers import DefaultRouter

from apps.contracts.views import ContractItemViewSet, ContractViewSet

router: DefaultRouter = DefaultRouter(trailing_slash=False)
router.register(prefix="contracts", viewset=ContractViewSet, basename="contract")
router.register(prefix="items", viewset=ContractItemViewSet, basename="contract-item")

urlpatterns: list[URLPattern | URLResolver] = [
    path("v1/", include(router.urls)),
]
