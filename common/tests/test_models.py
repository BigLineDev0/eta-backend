import pytest
from django.contrib.auth.models import AnonymousUser

from common.audit import record_audit
from common.models import AcademySettings, AuditLog, AuditSource, ImmutableRecordError
from common.sequences import next_number, next_reference

pytestmark = pytest.mark.django_db


class TestAuditLog:
    def test_record_audit_stores_target_and_values(self, make_user):
        actor = make_user(kind="staff")
        target = make_user()
        entry = record_audit(
            actor=actor,
            action="user.deactivate",
            target=target,
            before={"is_active": True},
            after={"is_active": False},
            reason="Fin de formation",
        )
        assert entry.actor == actor
        assert entry.source == AuditSource.WEB
        assert entry.target_type == "accounts.user"
        assert entry.target_id == target.pk
        assert entry.target_label == str(target)
        assert entry.after == {"is_active": False}

    def test_anonymous_actor_is_recorded_as_system(self):
        entry = record_audit(actor=AnonymousUser(), action="system.check", source=AuditSource.COMMAND)
        assert entry.actor is None

    def test_entry_cannot_be_modified_or_deleted(self):
        entry = record_audit(actor=None, action="system.check")
        entry.reason = "réécriture"
        with pytest.raises(ImmutableRecordError):
            entry.save()
        with pytest.raises(ImmutableRecordError):
            entry.delete()

    def test_bulk_update_and_delete_are_refused(self):
        record_audit(actor=None, action="system.check")
        with pytest.raises(ImmutableRecordError):
            AuditLog.objects.update(reason="x")
        with pytest.raises(ImmutableRecordError):
            AuditLog.objects.all().delete()
        assert AuditLog.objects.count() == 1


class TestSequences:
    def test_numbers_increase_without_duplicates(self):
        assert [next_number("lead", 2026) for _ in range(3)] == [1, 2, 3]

    def test_each_year_and_each_name_restart_at_one(self):
        next_number("lead", 2026)
        assert next_number("lead", 2027) == 1
        assert next_number("receipt", 2026) == 1

    def test_reference_format(self):
        assert next_reference("DEM", "lead", year=2026) == "DEM-2026-0001"
        assert next_reference("REC", "receipt", width=5, year=2026) == "REC-2026-00001"


class TestAcademySettings:
    def test_load_creates_defaults_once(self):
        settings = AcademySettings.load()
        assert settings.pk == 1
        assert settings.due_soon_days == 10
        assert settings.payment_verification_required is False
        assert settings.max_upload_mb == 10
        # Coordonnées : celles que l'académie publie sur son site (migration content.0002), rien d'autre.
        assert settings.official_email == "elitetechacademy@gmail.com"
        assert settings.official_phone == "+221 78 475 16 39"
        assert settings.address == "Mbour, Cheikh Mbaba Sow"
        assert settings.facebook_url == settings.presentation_video_id == ""
        assert AcademySettings.load().pk == 1
        assert AcademySettings.objects.count() == 1

    def test_second_instance_replaces_the_singleton(self):
        created_at = AcademySettings.load().created_at
        AcademySettings(due_soon_days=5).save()
        assert AcademySettings.objects.count() == 1
        reloaded = AcademySettings.load()
        assert reloaded.due_soon_days == 5
        assert reloaded.created_at == created_at

    def test_cannot_be_deleted(self):
        with pytest.raises(ImmutableRecordError):
            AcademySettings.load().delete()
