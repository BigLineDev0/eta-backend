"""Contenus du site dans l'administration Django : consultation seulement.

La rédaction et la publication passent par l'API (validation, journal).
"""

from django.contrib import admin

from apps.admissions.admin import ReadOnlyAdmin

from .models import FaqEntry, NewsItem, PageSeo, SiteText, Testimonial


@admin.register(FaqEntry)
class FaqEntryAdmin(ReadOnlyAdmin):
    list_display = ("question", "category", "status", "on_home", "on_admissions")
    list_filter = ("status", "category")


@admin.register(Testimonial)
class TestimonialAdmin(ReadOnlyAdmin):
    list_display = ("name", "course", "status", "consent_date")
    list_filter = ("status",)


@admin.register(NewsItem)
class NewsItemAdmin(ReadOnlyAdmin):
    list_display = ("title", "kind", "status", "published_at", "event_start")
    list_filter = ("status", "kind")


@admin.register(SiteText)
class SiteTextAdmin(ReadOnlyAdmin):
    list_display = ("key", "title", "updated_at")


@admin.register(PageSeo)
class PageSeoAdmin(ReadOnlyAdmin):
    list_display = ("page", "title", "updated_at")
