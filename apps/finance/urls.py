from django.urls import path
from rest_framework.routers import SimpleRouter

from . import views

router = SimpleRouter()
router.register("finance/installments", views.InstallmentViewSet, basename="installment")
router.register("finance/payments", views.PaymentViewSet, basename="payment")
router.register("finance/refunds", views.RefundViewSet, basename="refund")
router.register("finance/reminders", views.ReminderViewSet, basename="reminder")

urlpatterns = [
    path("finance/payment-methods/", views.PaymentMethodListView.as_view(), name="payment-methods"),
    path("finance/enrollments/<int:pk>/billing/", views.BillingView.as_view(), name="enrollment-billing"),
    path("enrollments/<int:pk>/discount/", views.DiscountView.as_view(), name="enrollment-discount"),
    path("finance/receipts/<str:number>/", views.ReceiptView.as_view(), name="receipt"),
    path("finance/receipts/<str:number>/pdf/", views.ReceiptPdfView.as_view(), name="receipt-pdf"),
    path("finance/receipts/<str:number>/send/", views.ReceiptEmailView.as_view(), name="receipt-send"),
    path("finance/summary/", views.SummaryView.as_view(), name="finance-summary"),
    path("finance/export/", views.PaymentExportView.as_view(), name="finance-export"),
    path(
        "finance/export/installments/",
        views.InstallmentExportView.as_view(),
        name="finance-export-installments",
    ),
    path("finance/export/refunds/", views.RefundExportView.as_view(), name="finance-export-refunds"),
    path("me/billing/", views.MyBillingView.as_view(), name="me-billing"),
    path("me/receipts/<str:number>/", views.MyReceiptView.as_view(), name="me-receipt"),
    path("me/receipts/<str:number>/pdf/", views.MyReceiptPdfView.as_view(), name="me-receipt-pdf"),
    *router.urls,
]
