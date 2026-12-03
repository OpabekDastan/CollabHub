"""Fill the database with a full demo: python manage.py seed_demo.

Creates niches (EN/RU/KK), businesses, bloggers with social accounts,
120+ campaigns, applications, contracts, posts, daily stats and reviews.
Two demo accounts are always ready (password Demo1234!):
    business@collabhub.kz  - a business with many campaigns
    blogger@collabhub.kz   - a blogger with applications and contracts
"""

import random
from datetime import timedelta
from decimal import Decimal
from typing import Any

from django.core.management.base import BaseCommand, CommandParser
from django.db import transaction
from django.utils import timezone

from apps.campaigns.models import (
    Campaign,
    CampaignPlatform,
    CampaignStatus,
    SavedCampaign,
)
from apps.collaborations.models import Collaboration, CollaborationStatus
from apps.contracts.models import ContentType, Contract, ContractItem, ContractStatus
from apps.deliverables.models import Deliverable, DeliverableStatsSnapshot, Review
from apps.users.models import (
    BloggerProfile,
    BusinessProfile,
    CustomUser,
    Niche,
    SocialAccount,
    SocialPlatform,
    UserRole,
)

DEMO_PASSWORD = "Demo1234!"
CAMPAIGN_COUNT = 130

NICHES = [
    ("Beauty", "beauty", "Красота", "Сұлулық", "Cosmetics, skincare and makeup."),
    (
        "Food & Drinks",
        "food",
        "Еда и напитки",
        "Тағам мен сусын",
        "Cafes, delivery, recipes.",
    ),
    (
        "Tech & Gadgets",
        "tech",
        "Техника и гаджеты",
        "Техника мен гаджеттер",
        "Phones, apps, electronics.",
    ),
    ("Fashion", "fashion", "Мода", "Сән", "Clothes, shoes and accessories."),
    (
        "Fitness & Health",
        "fitness",
        "Фитнес и здоровье",
        "Фитнес және денсаулық",
        "Gyms, sport food, wellness.",
    ),
    ("Travel", "travel", "Путешествия", "Саяхат", "Hotels, tours, airlines."),
    (
        "Education",
        "education",
        "Образование",
        "Білім",
        "Courses, schools, online learning.",
    ),
    ("Finance", "finance", "Финансы", "Қаржы", "Banks, cards, investments."),
    ("Gaming", "gaming", "Игры", "Ойындар", "Games, esports, streaming."),
    (
        "Kids & Family",
        "family",
        "Дети и семья",
        "Балалар мен отбасы",
        "Toys, parenting, family services.",
    ),
    (
        "Home & Interior",
        "home",
        "Дом и интерьер",
        "Үй және интерьер",
        "Furniture, decor, repair.",
    ),
    ("Auto", "auto", "Авто", "Авто", "Cars, service, accessories."),
]

BUSINESSES = [
    ("Qazaq Coffee", "Almaty", "food"),
    ("Nomad Skin Lab", "Almaty", "beauty"),
    ("Altyn Mobile", "Astana", "tech"),
    ("Dala Wear", "Almaty", "fashion"),
    ("Tumar Fitness Club", "Astana", "fitness"),
    ("SkyTrip KZ", "Almaty", "travel"),
    ("Bilim Online", "Shymkent", "education"),
    ("Qyran Bank", "Astana", "finance"),
    ("Steppe Esports", "Karaganda", "gaming"),
    ("Balapan Toys", "Almaty", "family"),
    ("Uy Decor", "Aktobe", "home"),
    ("Jol Motors", "Atyrau", "auto"),
    ("Aru Cosmetics", "Shymkent", "beauty"),
    ("Samsa House", "Taraz", "food"),
    ("Kok Tobe Tours", "Almaty", "travel"),
]

BLOGGERS = [
    ("Aigerim Sadykova", "aigerim.beauty", "Almaty", ["beauty", "fashion"]),
    ("Nurlan Tech", "nurlan.tech", "Astana", ["tech", "gaming"]),
    ("Dana Eats", "dana.eats", "Almaty", ["food", "travel"]),
    ("Arman Fit", "arman.fit", "Astana", ["fitness"]),
    ("Madina Style", "madina.style", "Shymkent", ["fashion", "beauty"]),
    ("Yerlan Travels", "yerlan.go", "Almaty", ["travel", "auto"]),
    ("Zhanna Mom", "zhanna.family", "Karaganda", ["family", "home"]),
    ("Bauyrzhan Plays", "baur.plays", "Almaty", ["gaming", "tech"]),
    ("Alina Money", "alina.finance", "Astana", ["finance", "education"]),
    ("Timur Drive", "timur.drive", "Atyrau", ["auto", "tech"]),
    ("Saule Home", "saule.home", "Aktobe", ["home", "family"]),
    ("Kamila Learns", "kamila.learns", "Almaty", ["education"]),
    ("Daniyar Food", "daniyar.food", "Taraz", ["food"]),
    ("Asel Glow", "asel.glow", "Almaty", ["beauty", "fitness"]),
    ("Ruslan Runs", "ruslan.runs", "Astana", ["fitness", "travel"]),
    ("Aruzhan Look", "aruzhan.look", "Shymkent", ["fashion"]),
    ("Islam Gadgets", "islam.gadgets", "Almaty", ["tech"]),
    ("Gulnaz Cooks", "gulnaz.cooks", "Kostanay", ["food", "family"]),
    ("Miras Games", "miras.games", "Almaty", ["gaming"]),
    ("Tomiris Trips", "tomiris.trips", "Astana", ["travel"]),
    ("Erzhan Biz", "erzhan.biz", "Almaty", ["finance"]),
    ("Leila Decor", "leila.decor", "Almaty", ["home"]),
]

TITLE_TEMPLATES = {
    "beauty": [
        "Spring skincare launch",
        "Lipstick review",
        "Glow serum unboxing",
        "Salon opening promo",
        "Sunscreen challenge",
    ],
    "food": [
        "New menu tasting",
        "Delivery promo code",
        "Coffee of the month",
        "Breakfast reels",
        "Street food review",
    ],
    "tech": [
        "Smartphone unboxing",
        "App launch review",
        "Wireless earbuds test",
        "Smart watch challenge",
        "Laptop back-to-school",
    ],
    "fashion": [
        "Autumn collection lookbook",
        "Sneaker drop",
        "Ethno style capsule",
        "Winter coats try-on",
        "Accessories haul",
    ],
    "fitness": [
        "30-day challenge",
        "Protein shake review",
        "Gym membership promo",
        "Yoga studio opening",
        "Running club invite",
    ],
    "travel": [
        "Weekend tour to Kolsai",
        "Hotel staycation",
        "Flight sale story",
        "Charyn canyon trip",
        "Turkestan heritage tour",
    ],
    "education": [
        "IELTS course promo",
        "Coding bootcamp review",
        "Online school webinar",
        "Math tutor app",
        "University open day",
    ],
    "finance": [
        "Cashback card launch",
        "Deposit promo",
        "Investing for beginners",
        "Mobile banking review",
        "Student card offer",
    ],
    "gaming": [
        "Tournament stream",
        "New game review",
        "Gaming chair unboxing",
        "Esports team promo",
        "Cyber club opening",
    ],
    "family": [
        "Toy store holiday promo",
        "Kids camp review",
        "Family cafe visit",
        "Baby food tasting",
        "Board games night",
    ],
    "home": [
        "Furniture makeover",
        "Kitchen decor haul",
        "Smart home setup",
        "Bedroom refresh",
        "Repair service review",
    ],
    "auto": [
        "Test drive story",
        "Car wash promo",
        "Winter tires review",
        "Car service visit",
        "Road trip with crossover",
    ],
}

DESCRIPTIONS = [
    "We are looking for authentic creators who will show our product in daily life. Clear brief, quick payment.",
    "Short format content with a promo code for followers. We share product samples and a detailed brief.",
    "Honest review wanted: what you liked and what can be better. Mention the brand and add a link.",
    "A series of stories during the campaign dates plus one main post. Audience mostly from Kazakhstan.",
    "Creative freedom: reels, carousel or video. We care about engagement more than reach.",
    "Launch campaign for a new line. We provide the product, the blogger keeps it after the shoot.",
]


class Command(BaseCommand):
    """Creates a complete demo dataset for the React frontend."""

    help = "Create demo users, 120+ campaigns, applications, contracts, posts, reviews."

    def add_arguments(self, parser: CommandParser) -> None:
        parser.add_argument(
            "--force",
            action="store_true",
            help="Create data even if demo users already exist.",
        )

    def make_user(
        self, email: str, name: str, role: str, staff: bool = False
    ) -> CustomUser:
        user: CustomUser | None = CustomUser.objects.filter(email=email).first()
        if user is None:
            user = CustomUser.objects.create_user(
                email=email,
                full_name=name,
                password=DEMO_PASSWORD,
                role=role,
                is_email_verified=True,
                is_staff=staff,
                is_superuser=staff,
            )
        return user

    @transaction.atomic
    def handle(self, *args: Any, **options: Any) -> None:
        if (
            CustomUser.objects.filter(email="business@collabhub.kz").exists()
            and not options["force"]
        ):
            self.stdout.write(
                self.style.WARNING("Demo data already exists. Use --force.")
            )
            return

        rng = random.Random(42)
        today = timezone.now().date()
        now = timezone.now()

        # ---------- niches ----------
        niches: dict[str, Niche] = {}
        for name, slug, name_ru, name_kk, description in NICHES:
            niche = Niche.objects.alive().filter(slug=slug).first()
            if niche is None:
                niche = Niche.objects.create(
                    name=name,
                    slug=slug,
                    name_ru=name_ru,
                    name_kk=name_kk,
                    description=description,
                )
            niches[slug] = niche

        # ---------- admin + demo accounts ----------
        self.make_user(
            "admin@collabhub.kz", "CollabHub Admin", UserRole.BUSINESS, staff=True
        )
        demo_business = self.make_user(
            "business@collabhub.kz", "Dastan Business", UserRole.BUSINESS
        )
        demo_blogger = self.make_user(
            "blogger@collabhub.kz", "Dastan Blogger", UserRole.BLOGGER
        )

        # ---------- businesses ----------
        businesses: list[tuple[CustomUser, str]] = []
        for index, (company, city, niche_slug) in enumerate(BUSINESSES):
            user = (
                demo_business
                if index == 0
                else self.make_user(
                    f"biz{index}@collabhub.kz", f"{company} Manager", UserRole.BUSINESS
                )
            )
            BusinessProfile.objects.get_or_create(
                user=user,
                defaults={
                    "company_name": company,
                    "city": city,
                    "website": f"https://{company.lower().replace(' ', '')}.kz",
                    "description": f"{company} is a growing brand from {city}.",
                },
            )
            businesses.append((user, niche_slug))

        # ---------- bloggers ----------
        bloggers: list[CustomUser] = []
        for index, (name, nickname, city, niche_slugs) in enumerate(BLOGGERS):
            user = (
                demo_blogger
                if index == 0
                else self.make_user(
                    f"blogger{index}@collabhub.kz", name, UserRole.BLOGGER
                )
            )
            profile, created = BloggerProfile.objects.get_or_create(
                user=user,
                defaults={
                    "nickname": nickname,
                    "city": city,
                    "bio": f"{name}: honest content about {', '.join(niche_slugs)}.",
                    "price_per_post": Decimal(rng.randint(20, 400) * 1000),
                },
            )
            if created:
                profile.niches.set([niches[slug] for slug in niche_slugs])
                for platform in rng.sample(SocialPlatform.values, k=rng.randint(1, 3)):
                    SocialAccount.objects.create(
                        blogger=profile,
                        platform=platform,
                        username=nickname.replace(".", "_"),
                        profile_url=f"https://{platform}.com/{nickname}",
                        followers_count=rng.randint(3, 900) * 1000,
                        is_verified=rng.random() < 0.6,
                    )
            bloggers.append(user)

        # ---------- campaigns ----------
        taken: set[tuple[int, str]] = set(
            Campaign.objects.values_list("business_id", "title")
        )
        campaigns: list[Campaign] = []
        for number in range(CAMPAIGN_COUNT):
            business, main_niche = (
                businesses[0] if number % 6 == 0 else rng.choice(businesses)
            )
            niche_slug = main_niche if rng.random() < 0.7 else rng.choice(list(niches))
            title = rng.choice(TITLE_TEMPLATES[niche_slug])
            base, suffix = title, 2
            while (business.id, title) in taken:
                title = f"{base} #{suffix}"
                suffix += 1
            taken.add((business.id, title))

            roll = rng.random()
            if roll < 0.72:
                status = CampaignStatus.ACTIVE
                start = today - timedelta(days=rng.randint(0, 25))
                end = today + timedelta(days=rng.randint(5, 80))
            elif roll < 0.86:
                status = CampaignStatus.DRAFT
                start = today + timedelta(days=rng.randint(1, 20))
                end = start + timedelta(days=rng.randint(10, 60))
            else:
                status = CampaignStatus.CLOSED
                end = today - timedelta(days=rng.randint(1, 40))
                start = end - timedelta(days=rng.randint(10, 50))
            campaign = Campaign.objects.create(
                business=business,
                niche=niches[niche_slug],
                title=title,
                description=rng.choice(DESCRIPTIONS),
                platform=rng.choice(CampaignPlatform.values),
                budget=Decimal(rng.randint(8, 300) * 10_000),
                start_date=start,
                end_date=end,
                status=status,
            )
            Campaign.objects.filter(pk=campaign.pk).update(
                created_at=now
                - timedelta(days=rng.randint(0, 60), hours=rng.randint(0, 23))
            )
            campaigns.append(campaign)

        # ---------- applications, contracts, posts, reviews ----------
        open_campaigns = [c for c in campaigns if c.status != CampaignStatus.DRAFT]
        pairs: set[tuple[int, int]] = set()
        demo_pairs = [(demo_blogger, c) for c in rng.sample(open_campaigns, 14)]
        demo_business_campaigns = [
            c for c in open_campaigns if c.business_id == demo_business.id
        ]
        demo_pairs += [
            (rng.choice(bloggers[1:]), c)
            for c in demo_business_campaigns
            for _ in range(2)
        ]
        random_pairs = [
            (rng.choice(bloggers), rng.choice(open_campaigns)) for _ in range(140)
        ]

        for blogger, campaign in demo_pairs + random_pairs:
            if (blogger.id, campaign.id) in pairs:
                continue
            pairs.add((blogger.id, campaign.id))
            profile = BloggerProfile.objects.get(user=blogger)
            price = min(
                campaign.budget, profile.price_per_post + rng.randint(-5, 20) * 1000
            )
            collaboration = Collaboration(
                campaign=campaign,
                blogger=blogger,
                message="Hi! I like your brand and my audience fits this campaign.",
                offered_price=max(price, Decimal("10000")),
            )
            collaboration.save()

            roll = rng.random()
            if campaign.status == CampaignStatus.CLOSED:
                final = (
                    CollaborationStatus.ACCEPTED
                    if roll < 0.5
                    else rng.choice(
                        [CollaborationStatus.REJECTED, CollaborationStatus.EXPIRED]
                    )
                )
            elif roll < 0.45:
                final = CollaborationStatus.SENT
            elif roll < 0.75:
                final = CollaborationStatus.ACCEPTED
            elif roll < 0.92:
                final = CollaborationStatus.REJECTED
            else:
                final = CollaborationStatus.WITHDRAWN
            if final != CollaborationStatus.SENT:
                collaboration.status = final
                collaboration.status_comment = {
                    CollaborationStatus.ACCEPTED: "Great profile, let's work!",
                    CollaborationStatus.REJECTED: "The audience does not fit this time.",
                    CollaborationStatus.WITHDRAWN: "Changed my plans.",
                    CollaborationStatus.EXPIRED: "No answer in time.",
                }[final]
                collaboration.save()
            if final != CollaborationStatus.ACCEPTED:
                continue

            contract_roll = rng.random()
            if campaign.status == CampaignStatus.CLOSED or contract_roll < 0.3:
                contract_status = ContractStatus.COMPLETED
            elif contract_roll < 0.6:
                contract_status = ContractStatus.IN_PROGRESS
            elif contract_roll < 0.8:
                contract_status = ContractStatus.AGREED
            else:
                contract_status = ContractStatus.DRAFT
            posts_count = rng.randint(1, 3)
            unit_price = (collaboration.offered_price / posts_count).quantize(
                Decimal("1")
            )
            contract = Contract.objects.create(
                collaboration=collaboration,
                total_amount=unit_price * posts_count,
                deadline=max(campaign.end_date, today + timedelta(days=3))
                if contract_status != ContractStatus.COMPLETED
                else campaign.end_date,
                status=contract_status,
            )
            ContractItem.objects.create(
                contract=contract,
                content_type=rng.choice(ContentType.values),
                quantity=posts_count,
                price=unit_price,
            )
            if contract_status not in (
                ContractStatus.IN_PROGRESS,
                ContractStatus.COMPLETED,
            ):
                continue

            submitted = (
                posts_count
                if contract_status == ContractStatus.COMPLETED
                else rng.randint(0, posts_count)
            )
            for post_number in range(submitted):
                views = rng.randint(2, 250) * 1000
                if contract_status == ContractStatus.COMPLETED:
                    post_status = Deliverable.Status.APPROVED
                else:
                    post_status = rng.choice(list(Deliverable.Status.values))
                post = Deliverable.objects.create(
                    contract=contract,
                    post_url=f"https://{campaign.platform}.com/p/{contract.pk}-{post_number}",
                    published_at=now - timedelta(days=rng.randint(1, 20)),
                    views=views,
                    likes=int(views * rng.uniform(0.02, 0.12)),
                    comments=int(views * rng.uniform(0.002, 0.02)),
                    status=post_status,
                    business_comment="Please add the promo code."
                    if post_status == Deliverable.Status.NEEDS_CHANGES
                    else "",
                )
                DeliverableStatsSnapshot.objects.bulk_create(
                    [
                        DeliverableStatsSnapshot(
                            deliverable=post,
                            date=today - timedelta(days=day),
                            views=int(post.views * (1 - day * 0.12)),
                            likes=int(post.likes * (1 - day * 0.12)),
                            comments=int(post.comments * (1 - day * 0.12)),
                        )
                        for day in range(6, -1, -1)
                    ]
                )

            if contract_status == ContractStatus.COMPLETED:
                business = campaign.business
                Review.objects.create(
                    contract=contract,
                    author=business,
                    target=blogger,
                    rating=rng.randint(3, 5),
                    comment="Good communication and nice content.",
                )
                if rng.random() < 0.7:
                    Review.objects.create(
                        contract=contract,
                        author=blogger,
                        target=business,
                        rating=rng.randint(4, 5),
                        comment="Clear brief and fast payment.",
                    )

        # ---------- favorites of the demo blogger ----------
        for campaign in rng.sample(
            [c for c in campaigns if c.status == CampaignStatus.ACTIVE], 6
        ):
            SavedCampaign.objects.get_or_create(
                user=demo_blogger,
                campaign=campaign,
                defaults={"note": "Apply next week"},
            )

        self.stdout.write(
            self.style.SUCCESS(
                f"Demo ready: {Campaign.objects.alive().count()} campaigns, "
                f"{Collaboration.objects.alive().count()} applications, "
                f"{Contract.objects.alive().count()} contracts, "
                f"{Deliverable.objects.alive().count()} posts. "
                f"Login: business@collabhub.kz / blogger@collabhub.kz, password {DEMO_PASSWORD}"
            )
        )
