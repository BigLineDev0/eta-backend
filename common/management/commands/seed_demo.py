"""Données de démonstration **fictives** pour le développement et les essais de l'interface.

ARCHITECTURE_TECHNIQUE §8 :
- refuse de s'exécuter hors développement (`DEBUG` faux ou réglages de production) ;
- refuse une base qui contient déjà des comptes réels (adresse hors du domaine de démonstration) ;
- aucun mot de passe dans le code : `--password` ou mot de passe généré, affiché une seule fois.

Les personnes sont inventées et leurs adresses utilisent le domaine réservé `demo.exemple.sn`. Les
montants sont les tarifs de référence du catalogue, à vérifier par l'académie. Pour repartir de zéro,
supprimer la base de développement puis relancer `migrate` et `seed_demo` (rien n'est supprimé ici :
le journal d'audit est inaltérable).
"""

import datetime
import secrets
from decimal import Decimal
from pathlib import Path

from django.conf import settings
from django.contrib.auth.password_validation import validate_password
from django.core.exceptions import ValidationError
from django.core.management import call_command
from django.core.management.base import BaseCommand, CommandError
from django.db import transaction
from django.test import override_settings
from django.utils import timezone

from apps.accounts import services as accounts
from apps.accounts.models import User
from apps.admissions import services as admissions
from apps.attendance import services as attendance
from apps.catalog.choices import ModuleProgress
from apps.catalog.models import Course
from apps.certificates import services as certificates
from apps.cohorts import services as cohorts
from apps.cohorts.models import CohortModule, Room
from apps.communications import services as communications
from apps.finance import services as finance
from apps.finance.models import PaymentMethod
from apps.learning import services as learning
from apps.learning.models import Submission
from apps.retention import services as retention
from apps.schedules import services as schedules
from apps.schedules.models import Seance
from apps.students import services as students

DEMO_DOMAIN = "demo.exemple.sn"
FRONTEND_PHOTOS = Path(settings.BASE_DIR).parent / "frontend" / "src" / "assets" / "images" / "photos"

# (identifiant, prénom, nom, rôle, emploi dans le jeu de démonstration). Deux responsables financiers
# et pédagogiques et deux administrateurs : le double contrôle (demande / approbation) reste jouable.
STAFF = [
    ("aminata.kebe", "Aminata", "Kébé", "manager", "pedagogy"),
    ("oumar.diatta", "Oumar", "Diatta", "manager", "finance"),
    ("mamadou.faye", "Mamadou", "Faye", "admin", "admin"),
    ("ndeye.sall", "Ndèye", "Sall", "admin", "direction"),
]
TRAINERS = [("ibrahima.diagne", "Ibrahima", "Diagne"), ("khadija.ba", "Khadija", "Ba")]
STUDENTS = [
    ("awa.ndiaye", "Awa", "Ndiaye"),
    ("moussa.diop", "Moussa", "Diop"),
    ("mariama.ba", "Mariama", "Ba"),
    ("cheikh.fall", "Cheikh", "Fall"),
    ("fatou.sow", "Fatou", "Sow"),
]


def demo_email(local: str) -> str:
    return f"{local}@{DEMO_DOMAIN}"


class Command(BaseCommand):
    help = "Peuple une base de développement vide avec des données de démonstration fictives."

    def add_arguments(self, parser):
        parser.add_argument(
            "--password",
            help="Mot de passe commun des comptes de démonstration (sinon, généré et affiché une fois).",
        )

    def handle(self, *args, password=None, **options):
        self._guard()
        password = password or secrets.token_urlsafe(12)
        try:
            validate_password(password)
        except ValidationError as error:
            raise CommandError(" ".join(error.messages)) from error

        # Les invitations des comptes fictifs ne sont pas envoyées : les mots de passe sont posés ici.
        silent_mail = override_settings(EMAIL_BACKEND="django.core.mail.backends.locmem.EmailBackend")
        with silent_mail, transaction.atomic():
            people = self._accounts(password)
            summary = self._training(people)

        self.stdout.write(
            self.style.SUCCESS("\nDonnées de démonstration créées (personnes et dossiers fictifs).")
        )
        self.stdout.write(f"Mot de passe commun (affiché une seule fois) : {password}")
        self.stdout.write("Comptes :")
        for label, user in people["listing"]:
            self.stdout.write(f"  {label:<28} {user.email}")
        for line in summary:
            self.stdout.write(line)

    # --- Garde-fous ---

    def _guard(self):
        module = getattr(settings, "SETTINGS_MODULE", "") or ""
        if not settings.DEBUG or module.endswith("production"):
            raise CommandError(
                "seed_demo est réservé au développement : jamais de données fictives en production."
            )
        real = User.objects.filter(is_superuser=False).exclude(email__iendswith=f"@{DEMO_DOMAIN}")
        if real.exists():
            raise CommandError(
                "La base contient déjà des comptes réels : les données de démonstration ne s'y mélangent pas."
            )
        if User.objects.filter(email__iendswith=f"@{DEMO_DOMAIN}").exists():
            raise CommandError(
                "Les données de démonstration sont déjà présentes. Pour repartir de zéro : supprimer la base "
                "de développement, puis `migrate` et `seed_demo`."
            )

    # --- Comptes ---

    def _activate(self, user, password):
        accounts.set_password(user=user, new_password=password)
        if not user.is_active:
            User.objects.filter(pk=user.pk).update(is_active=True)
            user.refresh_from_db()
        return user

    def _accounts(self, password):
        people = {"staff": {}, "trainers": [], "students": [], "listing": []}
        labels = {"manager": "Responsable", "admin": "Administrateur"}
        for local, first, last, role, slot in STAFF:
            user = accounts.create_account(
                actor=None, email=demo_email(local), first_name=first, last_name=last, role=role
            )
            people["staff"][slot] = self._activate(user, password)
            people["listing"].append((labels[role], user))
        for local, first, last in TRAINERS:
            user = accounts.create_account(
                actor=None, email=demo_email(local), first_name=first, last_name=last, role="trainer"
            )
            people["trainers"].append(self._activate(user, password))
            people["listing"].append(("Formateur", user))
        for local, first, last in STUDENTS:
            profile = students.create_student(
                actor=None, data={"email": demo_email(local), "first_name": first, "last_name": last}
            )
            self._activate(profile.user, password)
            people["students"].append(profile)
            people["listing"].append(("Apprenant", profile.user))
        return people

    # --- Catalogue, sessions, promotions, inscriptions ---

    def _training(self, people):
        options = {"publish": True}
        if FRONTEND_PHOTOS.is_dir():
            options["images_dir"] = FRONTEND_PHOTOS
        call_command("load_initial_catalog", stdout=self.stdout, **options)

        today = timezone.localdate()
        pedagogy, finance = people["staff"]["pedagogy"], people["staff"]["finance"]
        lead, assistant = (user.trainer_profile for user in people["trainers"])
        awa, moussa, mariama, cheikh, fatou = people["students"]

        web = Course.objects.get(slug="developpement-web")
        current = self._session(
            pedagogy, web, "Session d'octobre (démonstration)", today - datetime.timedelta(weeks=10), weeks=16
        )
        cohorts.start_session(actor=pedagogy, session=current)
        room = Room.objects.create(name="Salle 1 (démonstration)", capacity=20)
        # Une session = une promotion : le groupe est né avec la session ; on renseigne son organisation
        # (rythme des séances créées plus bas : lundi, mercredi, vendredi, 9 h – 12 h).
        promotion = current.cohorts.get()
        cohorts.update_cohort(
            actor=pedagogy,
            cohort=promotion,
            data={
                "short_name": "DW-A",
                "room": room,
                "weekdays": [0, 2, 4],
                "start_time": datetime.time(9),
                "end_time": datetime.time(12),
            },
        )
        cohorts.assign_trainer(
            actor=pedagogy, cohort=promotion, trainer=lead, role="lead", start_date=current.start_date
        )
        for profile in (awa, moussa, mariama, cheikh):
            self._enroll(finance, profile, current, promotion)
        progress = list(CohortModule.objects.filter(cohort=promotion).order_by("module__order"))
        for item in progress[:3]:
            cohorts.set_module_progress(actor=pedagogy, progress=item, status=ModuleProgress.DONE)
        if len(progress) > 3:
            cohorts.set_module_progress(
                actor=pedagogy, progress=progress[3], status=ModuleProgress.IN_PROGRESS
            )
        life = self._school_life(people, promotion, [item.module for item in progress])

        # Parcours terminé avec attestation délivrée, pour essayer la vérification publique.
        it = Course.objects.get(slug="informatique-outils-numeriques")
        past = self._session(
            pedagogy,
            it,
            "Session de printemps (démonstration)",
            today - datetime.timedelta(weeks=30),
            weeks=16,
        )
        cohorts.start_session(actor=pedagogy, session=past)
        finished = past.cohorts.get()
        cohorts.assign_trainer(
            actor=pedagogy, cohort=finished, trainer=assistant, role="lead", start_date=past.start_date
        )
        enrollment = self._enroll(finance, fatou, past, finished)
        for item in CohortModule.objects.filter(cohort=finished):
            cohorts.set_module_progress(actor=pedagogy, progress=item, status=ModuleProgress.DONE)
        # Attestation délivrée seulement une fois tout l'échéancier réglé (décision du 23/12/2026).
        self._settle(finance, enrollment)
        certificate = certificates.issue(actor=pedagogy, enrollment=enrollment)

        # Session à venir, ouverte à la préinscription (liste du formulaire public).
        design = Course.objects.get(slug="infographie-design-numerique")
        upcoming = self._session(
            pedagogy,
            design,
            "Session de février (démonstration)",
            today + datetime.timedelta(weeks=7),
            weeks=16,
            registration_open=True,
        )

        leads = self._admissions(people, design, upcoming)

        return [
            f"Session en cours : {web.title} — {current.label}, 4 apprenants confirmés, {life}.",
            f"Attestation délivrée : {certificate.number}, "
            f"code de vérification {certificate.verification_code}.",
            f"Session ouverte à la préinscription : {design.title}, "
            f"à partir du {upcoming.start_date:%d/%m/%Y}.",
            f"Demandes d'admission : {leads}.",
        ]

    # --- Demandes d'admission, à chaque étape du parcours (sans coordonnées téléphoniques inventées) ---

    def _admissions(self, people, course, session):
        finance = people["staff"]["finance"]
        pedagogy = people["staff"]["pedagogy"]
        rows = [
            ("Ousmane", "Diallo", "website", "new", "Je souhaite des informations sur les horaires du soir."),
            ("Khady", "Mbaye", "whatsapp", "to_contact", ""),
            ("Ibrahima", "Sow", "social_media", "in_discussion", ""),
            ("Astou", "Gueye", "website", "pre_registered", "Disponible à partir de février."),
            ("Pape", "Ndiaye", "word_of_mouth", "waiting", ""),
            ("Coumba", "Diop", "walk_in", "accepted", ""),
        ]
        steps = {
            "to_contact": ["to_contact"],
            "in_discussion": ["to_contact", "in_discussion"],
            "pre_registered": ["to_contact", "in_discussion", "pre_registered"],
            "waiting": ["to_contact", "in_discussion", "pre_registered"],
            "accepted": ["to_contact", "in_discussion", "pre_registered"],
        }
        for first, last, channel, status, message in rows:
            data = {
                "first_name": first,
                "last_name": last,
                "email": f"{first}.{last}.prospect@{DEMO_DOMAIN}".lower(),
                "origin_channel": channel,
                "course": course,
                "preferred_session": session,
                "message": message,
            }
            if status != "new":
                data["owner"] = finance
            lead = admissions.create_lead(actor=finance, data=data)
            for target in steps.get(status, []):
                admissions.change_status(actor=finance, lead=lead, status=target)
                if target == "in_discussion":
                    admissions.add_activity(
                        actor=finance,
                        lead=lead,
                        kind="call",
                        outcome="Joint",
                        text="Échange de démonstration : présentation du programme et des modalités.",
                    )
            if status == "waiting":
                admissions.decide(
                    actor=pedagogy,
                    lead=lead,
                    decision="waiting",
                    comment="Dossier à compléter (démonstration).",
                )
            elif status == "accepted":
                admissions.decide(actor=pedagogy, lead=lead, decision="accepted")
        return f"{len(rows)} demandes, de « nouvelle » à « acceptée »"

    # --- Vie de la promotion en cours : séances, appels, ressources, devoirs, notes, paiements ---

    def _school_life(self, people, promotion, modules):
        pedagogy, finance_user = people["staff"]["pedagogy"], people["staff"]["finance"]
        trainer = people["trainers"][0]
        enrollments = {
            e.student.user.email.split("@")[0]: e
            for e in promotion.enrollments.select_related("student__user")
        }
        current, previous = modules[3], modules[2]
        now = timezone.localtime()
        today = now.date()

        # Séances : lundi, mercredi et vendredi, 9 h – 12 h, de trois semaines avant à trois semaines après.
        monday = today - datetime.timedelta(days=today.weekday())
        seances = []
        for week in range(-3, 4):
            for weekday in (0, 2, 4):
                day = monday + datetime.timedelta(weeks=week, days=weekday)
                start = timezone.make_aware(datetime.datetime.combine(day, datetime.time(9)))
                module = previous if week < -1 else current
                seance, _ = schedules.create_seance(
                    actor=pedagogy,
                    cohort=promotion,
                    data={
                        "title": module.title,
                        "module": module,
                        "starts_at": start,
                        "ends_at": start + datetime.timedelta(hours=3),
                    },
                )
                seances.append(seance)

        # Appel des séances terminées : quelques retards et absences, pour un historique réaliste.
        exceptions = {"moussa.diop": {1: "absent", 4: "late", 7: "absent"}, "awa.ndiaye": {5: "late"}}
        # La dernière séance terminée reste sans appel : un « appel à saisir » pour le formateur.
        past = [seance for seance in seances if seance.ends_at <= now][:-1]
        for index, seance in enumerate(past):
            entries = [
                {"enrollment": enrollment.pk, "status": exceptions.get(name, {}).get(index, "present")}
                for name, enrollment in enrollments.items()
            ]
            attendance.record_sheet(actor=trainer, seance=seance, entries=entries)
        upcoming = [seance for seance in seances if seance.starts_at > now]
        if len(upcoming) > 4:
            schedules.cancel_seance(
                actor=pedagogy, seance=upcoming[4], reason="Formateur indisponible (démonstration)."
            )

        # Ressources publiées des modules déjà ouverts (liens fictifs du domaine de démonstration).
        for module in modules[:4]:
            learning.create_resource(
                actor=trainer,
                data={
                    "cohort": promotion,
                    "module": module,
                    "title": f"Support de cours — {module.title}",
                    "kind": "link",
                    "url": f"https://{DEMO_DOMAIN}/ressources/module-{module.order}",
                    "is_published": True,
                },
            )

        # Devoirs : un corrigé, un en correction, un à rendre, un non rendu par certains.
        def assignment(title, kind, module, due, mandatory=False, rubric=()):
            item = learning.create_assignment(
                actor=trainer,
                cohort=promotion,
                data={
                    "title": title,
                    "kind": kind,
                    "module": module,
                    "instructions": "Consignes de démonstration : réalisez l'exercice et partagez le lien.",
                    "due_at": timezone.make_aware(datetime.datetime.combine(due, datetime.time(23, 59))),
                    "submission_mode": "link",
                    "is_mandatory": mandatory,
                    "rubric": [{"label": label} for label in rubric],
                },
            )
            return learning.publish_assignment(actor=trainer, assignment=item)

        def hand_in(item, name, days_before_due=1):
            submission = learning.submit(
                actor=enrollments[name].student.user,
                assignment=item,
                enrollment=enrollments[name],
                link=f"https://{DEMO_DOMAIN}/rendus/{name}/{item.pk}",
            )
            submitted = min(item.due_at - datetime.timedelta(days=days_before_due), now)
            Submission.objects.filter(pk=submission.pk).update(submitted_at=submitted, is_late=False)
            return submission

        graded = assignment(
            "Maquette responsive", "exercise", previous, today - datetime.timedelta(days=16), True
        )
        scores = {"awa.ndiaye": 15.5, "moussa.diop": 11, "mariama.ba": 13, "cheikh.fall": 9.5}
        for name, score in scores.items():
            learning.grade_submission(
                actor=trainer,
                submission=hand_in(graded, name),
                score=Decimal(str(score)),
                feedback="Retour de démonstration : structure claire, soignez l'adaptation mobile.",
                publish=True,
            )
        quiz = assignment("Quiz : bases de JavaScript", "quiz", current, today - datetime.timedelta(days=3))
        for name in ("awa.ndiaye", "mariama.ba", "moussa.diop"):
            hand_in(quiz, name)
        project = assignment(
            "Mini-projet : liste de tâches",
            "project",
            current,
            today + datetime.timedelta(days=6),
            True,
            rubric=("Structure du code", "Fonctionnalités attendues", "Présentation du rendu"),
        )
        hand_in(project, "mariama.ba")

        # Paiements : frais d'inscription et premières mensualités, un retard pour Moussa et Cheikh.
        cash = PaymentMethod.objects.get(code="cash")
        paid = {"awa.ndiaye": 3, "moussa.diop": 1, "mariama.ba": 2, "cheikh.fall": 1}
        for name, count in paid.items():
            enrollment = enrollments[name]
            for installment in enrollment.installments.order_by("due_date", "rank")[:count]:
                finance.record_payment(
                    actor=finance_user,
                    enrollment=enrollment,
                    amount=installment.amount_due,
                    paid_on=min(installment.due_date, today),
                    method=cash,
                )
        # Signalement du formateur : absences répétées de Moussa (une alerte n'est jamais un abandon).
        retention.report(
            actor=trainer,
            enrollment=enrollments["moussa.diop"],
            signals=["repeated_absences"],
            comment="Deux absences non justifiées en trois semaines (démonstration).",
        )
        # Annonces fictives : une du formateur à sa promotion, une générale de la pédagogie.
        communications.publish_announcement(
            actor=trainer,
            cohort=promotion,
            title="Atelier de soutien JavaScript samedi (démonstration)",
            body="Un atelier facultatif est proposé samedi de 10 h à 12 h pour reprendre les événements "
            "et le DOM. Apportez vos questions.",
            audience="students",
        )
        communications.publish_announcement(
            actor=pedagogy,
            cohort=None,
            title="Horaires d'accueil (démonstration)",
            body="Annonce d'exemple : les horaires réels de l'accueil seront communiqués par l'académie.",
            audience="all",
        )
        held = Seance.objects.filter(cohort=promotion, status="held").count()
        return f"{len(seances)} séances dont {held} tenues, 3 devoirs, des paiements et 2 annonces"

    def _session(self, actor, course, label, start, *, weeks, registration_open=False):
        session = cohorts.create_session(
            actor=actor,
            course=course,
            data={
                "label": label,
                "start_date": start,
                "end_date": start + datetime.timedelta(weeks=weeks),
                "delivery_mode": course.delivery_modes[0],
                "installments_count": 3,
                "first_installment_date": start + datetime.timedelta(days=30),
                "registration_open": registration_open,
            },
        )
        return cohorts.publish_session(actor=actor, session=session)

    def _settle(self, actor, enrollment):
        """Règle chaque échéance de l'inscription (paiements fictifs en espèces, à leur date)."""
        cash = PaymentMethod.objects.get(code="cash")
        today = timezone.localdate()
        for installment in enrollment.installments.order_by("due_date", "rank"):
            finance.record_payment(
                actor=actor,
                enrollment=enrollment,
                amount=installment.amount_due,
                paid_on=min(installment.due_date, today),
                method=cash,
            )

    def _enroll(self, actor, profile, session, cohort):
        enrollment = students.create_enrollment(actor=actor, student=profile, session=session, cohort=cohort)
        return students.confirm(actor=actor, enrollment=enrollment)
