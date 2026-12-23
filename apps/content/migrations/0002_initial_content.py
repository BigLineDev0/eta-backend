"""Contenu initial du site : les textes et questions publiés jusqu'ici dans l'interface (WEB-001, WEB-005).

Reprend `frontend/src/data/faq.js`, `data/institution.js` et les coordonnées de `config/site.js`, pour que le
site reste identique le jour de la mise en service. Les coordonnées ne remplacent que des champs vides.
Aucun témoignage ni actualité n'est créé : ils ne s'inventent pas.
"""

from django.db import migrations
from django.utils import timezone

FAQ = [
    {
        "category": "formations",
        "question": "Quelles formations proposez-vous ?",
        "answer": "Cinq parcours : Développement Web, Informatique et outils numériques, Infographie et design numérique, Cours de renforcement en informatique, Initiation au numérique. Chaque fiche formation détaille les objectifs, le programme, les prérequis et les modalités.",
        "position": 10,
        "on_home": True,
        "on_admissions": False
    },
    {
        "category": "formations",
        "question": "Faut-il déjà avoir des connaissances en informatique ?",
        "answer": "Pas forcément. L’initiation au numérique et la formation Informatique et outils numériques ne demandent aucun prérequis technique. Le Développement Web et l’Infographie supposent simplement d’être à l’aise avec un ordinateur. En cas de doute, l’équipe vous oriente lors de l’échange qui suit votre préinscription.",
        "position": 20,
        "on_home": True,
        "on_admissions": True
    },
    {
        "category": "formations",
        "question": "Combien de temps dure une formation ?",
        "answer": "Les formations professionnelles durent généralement de 3 à 4 mois. La durée des cours de renforcement et de l’initiation s’adapte à vos besoins et se définit avec l’équipe.",
        "position": 30,
        "on_home": True,
        "on_admissions": False
    },
    {
        "category": "formations",
        "question": "Les cours ont-ils lieu en présentiel ou en ligne ?",
        "answer": "Selon la formation : en présentiel, en ligne ou en format hybride. Les modalités disponibles sont indiquées sur chaque fiche, et vous pouvez préciser votre préférence lors de la préinscription.",
        "position": 40,
        "on_home": True,
        "on_admissions": False
    },
    {
        "category": "admission",
        "question": "Comment s’inscrire ?",
        "answer": "Commencez par la préinscription en ligne. Un membre de l’équipe vous contacte pour échanger sur votre projet et vos disponibilités, l’académie confirme ensuite votre admission et vous communique votre planning.",
        "position": 50,
        "on_home": True,
        "on_admissions": False
    },
    {
        "category": "admission",
        "question": "La préinscription vaut-elle inscription ?",
        "answer": "Non. La préinscription est une demande sans engagement qui permet à l’équipe de vous recontacter. Votre inscription est confirmée après l’échange avec l’équipe, l’étude de votre candidature et l’accord sur les conditions financières.",
        "position": 60,
        "on_home": True,
        "on_admissions": True
    },
    {
        "category": "admission",
        "question": "J’hésite entre deux formations. Comment choisir ?",
        "answer": "Indiquez la formation qui vous attire le plus lors de la préinscription et précisez votre hésitation dans votre message. L’équipe fait le point avec vous sur votre niveau, vos objectifs et vos disponibilités pour vous orienter vers le parcours adapté.",
        "position": 70,
        "on_home": False,
        "on_admissions": True
    },
    {
        "category": "tarifs",
        "question": "Combien coûte une formation ?",
        "answer": "Pour les formations professionnelles : 10 000 FCFA de frais d’inscription, puis une mensualité de 7 500 FCFA. Les tarifs des cours de renforcement et de l’initiation sont communiqués sur demande, selon la formule retenue.",
        "position": 80,
        "on_home": True,
        "on_admissions": False
    },
    {
        "category": "tarifs",
        "question": "Comment se règle la formation ?",
        "answer": "Un échéancier vous est remis à l’inscription : frais d’inscription, puis mensualités aux dates convenues. Les moyens de paiement acceptés vous sont précisés lors de l’échange avec l’équipe.",
        "position": 90,
        "on_home": False,
        "on_admissions": True
    },
    {
        "category": "tarifs",
        "question": "Et si je rencontre une difficulté pour payer une mensualité ?",
        "answer": "Parlez-en à l’équipe le plus tôt possible. Un aménagement de votre échéancier peut être étudié : une difficulté passagère ne doit pas interrompre votre formation sans qu’une solution ait été recherchée avec vous.",
        "position": 100,
        "on_home": False,
        "on_admissions": True
    },
    {
        "category": "suivi",
        "question": "Comment ma progression est-elle suivie ?",
        "answer": "Vos formateurs suivent vos présences, vos exercices et vos évaluations tout au long du parcours. Chaque rendu est corrigé et accompagné d’un retour pour vous aider à progresser.",
        "position": 110,
        "on_home": False,
        "on_admissions": False
    },
    {
        "category": "suivi",
        "question": "Que se passe-t-il si je décroche ou prends du retard ?",
        "answer": "Absences répétées, travaux en retard, baisse de résultats : dès les premiers signes, un membre de l’équipe prend contact avec vous. Ensemble, vous cherchez une solution, comme un soutien pédagogique ou une adaptation d’horaire. Une absence n’est jamais considérée à elle seule comme un abandon.",
        "position": 120,
        "on_home": False,
        "on_admissions": False
    },
    {
        "category": "attestation",
        "question": "Reçoit-on une attestation en fin de formation ?",
        "answer": "Une attestation est délivrée lorsque les conditions définies pour la formation sont remplies : présence, évaluations et réalisation du programme. Sa délivrance est validée par l’académie, et chaque attestation porte un numéro unique.",
        "position": 130,
        "on_home": False,
        "on_admissions": False
    },
    {
        "category": "attestation",
        "question": "Comment un employeur peut-il vérifier une attestation ?",
        "answer": "En saisissant le code de vérification de l’attestation sur la page « Vérifier une attestation » du site. Pour une attestation délivrée avant la mise en service de ce contrôle en ligne, il suffit de contacter l’académie.",
        "position": 140,
        "on_home": False,
        "on_admissions": False
    },
    {
        "category": "pratique",
        "question": "Où se trouve l’académie et quand peut-on vous joindre ?",
        "answer": "Notre accueil se situe à Mbour, Cheikh Mbaba Sow. Joignez-nous au +221 78 475 16 39 (16h - 19h) ou par e-mail à elitetechacademy@gmail.com.",
        "position": 150,
        "on_home": False,
        "on_admissions": False
    }
]

TEXTS = {
    "about_preview": {
        "title": "Une académie engagée dans la formation des talents technologiques.",
        "body": "Depuis 2022, notre équipe de formateurs et de développeurs accompagne étudiants, débutants, professionnels et personnes en reconversion dans l'acquisition de compétences numériques solides."
    },
    "mission": {
        "title": "Notre mission",
        "body": "Former les talents numériques de demain à travers des formations professionnelles, des cours de renforcement, des initiations au numérique et un accompagnement pédagogique."
    },
    "vision": {
        "title": "Notre vision",
        "body": "Développer une académie reconnue pour la qualité de son accompagnement, la pertinence de ses formations et la progression de ses apprenants."
    },
    "approach": {
        "title": "Notre approche",
        "body": "Apprendre avec méthode, pratiquer avec confiance et progresser vers des compétences utiles, en présentiel, à distance ou en format hybride."
    },
    "history": {
        "title": "Une équipe de passionnés, une ambition qui grandit.",
        "body": "L'initiative est née en 2022, portée par une équipe de passionnés et de développeurs réunis autour de formations et de cours de renforcement en informatique, d'abord sous le nom Groupe Codeur.\n\nElle se structure aujourd'hui sous le nom ELITE TECH ACADEMY, avec une ambition claire : professionnaliser l'accompagnement des apprenants et faire de chaque parcours une réussite durable."
    },
    "engagement": {
        "title": "Former aujourd’hui les compétences qui construiront demain.",
        "body": "Le numérique transforme les métiers, les études et l'entrepreneuriat. ELITE TECH ACADEMY accompagne celles et ceux qui veulent y prendre leur place, avec des formations exigeantes, accessibles et tournées vers la pratique.\n\nChaque parcours associe un apprentissage structuré, des mises en situation concrètes et un suivi attentif de la progression, pour que chaque compétence acquise soit une compétence maîtrisée."
    }
}

CONTACT = {
    "address": "Mbour, Cheikh Mbaba Sow",
    "official_phone": "+221 78 475 16 39",
    "official_email": "elitetechacademy@gmail.com",
    "opening_hours": "16h - 19h",
}


def load(apps, schema_editor):
    FaqEntry = apps.get_model("content", "FaqEntry")  # noqa: N806
    SiteText = apps.get_model("content", "SiteText")  # noqa: N806
    AcademySettings = apps.get_model("common", "AcademySettings")  # noqa: N806
    now = timezone.now()
    if not FaqEntry.objects.exists():
        FaqEntry.objects.bulk_create(
            FaqEntry(**entry, status="published", published_at=now) for entry in FAQ
        )
    for key, text in TEXTS.items():
        SiteText.objects.get_or_create(key=key, defaults=text)
    config, _ = AcademySettings.objects.get_or_create(pk=1)
    changed = [field for field, value in CONTACT.items() if not getattr(config, field)]
    for field in changed:
        setattr(config, field, CONTACT[field])
    if changed:
        config.save(update_fields=changed)


class Migration(migrations.Migration):
    dependencies = [
        ("content", "0001_initial"),
        ("common", "0002_public_site_settings"),
    ]

    operations = [migrations.RunPython(load, migrations.RunPython.noop)]
