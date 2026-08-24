import asyncio
import logging
import sys
import uuid

from sqlalchemy import select

from app.core.database import AsyncSessionLocal
from app.core.security import get_password_hash
from app.models.certificate import Certificate, CertificateStatus, CertificateType
from app.models.dataset import Dataset, DatasetStatus, Owner
from app.models.user import User, UserRole, UserStatus
from app.models.privacy_profile import PrivacyProfile

logger = logging.getLogger(__name__)


async def _get_or_create_user(db, email: str, defaults: dict):
    """Fetch existing user or create one with *defaults*."""
    result = await db.execute(select(User).where(User.email == email))
    user = result.scalar_one_or_none()
    if not user:
        user = User(**defaults)
        db.add(user)
        await db.commit()
        await db.refresh(user)
    return user


async def seed():
    try:
        async with AsyncSessionLocal() as db:
            # 1. Base Users
            admin = await _get_or_create_user(
                db,
                "admin@admin.com",
                {
                    "first_name": "Admin",
                    "middle_name": None,
                    "last_name": "System",
                    "email": "admin@admin.com",
                    "hashed_password": get_password_hash("admin"),
                    "security_question": "Default question",
                    "hashed_security_answer": get_password_hash("admin"),
                    "role": UserRole.ADMIN,
                    "status": UserStatus.ACTIVE,
                },
            )
            client = await _get_or_create_user(
                db,
                "client@client.com",
                {
                    "first_name": "Client",
                    "middle_name": None,
                    "last_name": "User",
                    "email": "client@client.com",
                    "hashed_password": get_password_hash("client"),
                    "security_question": "Default question",
                    "hashed_security_answer": get_password_hash("client"),
                    "role": UserRole.CLIENT,
                    "status": UserStatus.ACTIVE,
                },
            )

            # 2. Generic Owner
            result = await db.execute(select(Owner).where(Owner.first_name == "Sample", Owner.last_name == "Owner"))
            sample_owner = result.scalar_one_or_none()
            if not sample_owner:
                sample_owner = Owner(
                    first_name="Sample", last_name="Owner", orcid_id="0000-0000-0000-0000", user_id=admin.id
                )
                db.add(sample_owner)
                await db.commit()
                await db.refresh(sample_owner)


            # =========================================================================
            # PRIVACY PROFILES (COLE O NOSSO NOVO CÓDIGO EXATAMENTE AQUI)
            # =========================================================================
            res_profiles = await db.execute(select(PrivacyProfile))
            if not res_profiles.scalars().first():
                logger.info("Seeding default Privacy Profiles...")
                default_profiles = [
                    PrivacyProfile(
                        name="High Privacy",
                        level="high_privacy",
                        strategy_params={
                            "k_anonymity": {"k": 10},
                            "proportional": {"alpha": 0.1},
                            "differential_privacy": {"epsilon": 0.1}
                        }
                    ),
                    PrivacyProfile(
                        name="Balanced",
                        level="balanced",
                        strategy_params={
                            "k_anonymity": {"k": 5},
                            "proportional": {"alpha": 0.5},
                            "differential_privacy": {"epsilon": 1.0}
                        }
                    ),
                    PrivacyProfile(
                        name="High Utility",
                        level="high_utility",
                        strategy_params={
                            "k_anonymity": {"k": 2},
                            "proportional": {"alpha": 0.9},
                            "differential_privacy": {"epsilon": 5.0}
                        }
                    )
                ]
                db.add_all(default_profiles)
                await db.flush()
            # =========================================================================


            # =========================================================================
            # ADMIN DATA (To prove isolation)
            # =========================================================================

            # Admin Dataset
            res_admin_ds = await db.execute(select(Dataset).where(Dataset.title == "Admin Secret Financials"))
            ds_admin = res_admin_ds.scalar_one_or_none()
            if not ds_admin:
                ds_admin = Dataset(
                    title="Admin Secret Financials",
                    abstract="Admin only data.",
                    description="Top secret.",
                    keywords=["admin", "secret", "finance"],
                    keywords_number=3,
                    owners_number=1,
                    uploaded_by_user_id=admin.id,
                    anonymization_algorithm="k_anonymity",
                    status=DatasetStatus.PROCESSED,
                )
                ds_admin.owners.append(sample_owner)
                db.add(ds_admin)
                await db.flush()

                db.add(
                    Certificate(
                        dataset_id=ds_admin.id,
                        dataset_name=ds_admin.title,
                        certificate_type=CertificateType.ANONYMIZATION,
                        algorithm="k_anonymity",
                        status=CertificateStatus.COMPLETED,
                        hash_sha256="admin_hash_1...",
                        certificate_identifier=str(uuid.uuid4()),
                        owner_user_id=admin.id,
                    )
                )

            # Admin Orphan
            res_admin_orphan = await db.execute(
                select(Certificate).where(Certificate.dataset_name == "Admin Deleted Legacy")
            )
            if not res_admin_orphan.scalars().first():
                db.add(
                    Certificate(
                        dataset_id=None,
                        dataset_name="Admin Deleted Legacy",
                        certificate_type=CertificateType.ANONYMIZATION,
                        algorithm="differential_privacy",
                        status=CertificateStatus.COMPLETED,
                        hash_sha256="admin_hash_2...",
                        certificate_identifier=str(uuid.uuid4()),
                        owner_user_id=admin.id,
                    )
                )

            # =========================================================================
            # CLIENT DATA (Volume, collision and happy path)
            # =========================================================================

            # Complete Dataset (Client)
            result = await db.execute(select(Dataset).where(Dataset.title == "Complete Test Dataset"))
            ds_complete = result.scalar_one_or_none()
            if not ds_complete:
                ds_complete = Dataset(
                    title="Complete Test Dataset",
                    abstract="Abstract for a complete dataset.",
                    description="Contains both certificates.",
                    keywords=["complete", "test", "data"],
                    keywords_number=3,
                    owners_number=1,
                    uploaded_by_user_id=client.id,
                    anonymization_algorithm="k_anonymity",
                    status=DatasetStatus.PROCESSED,
                )
                db.add(ds_complete)
                await db.flush()

                db.add(
                    Certificate(
                        dataset_id=ds_complete.id,
                        dataset_name=ds_complete.title,
                        certificate_type=CertificateType.ANONYMIZATION,
                        algorithm="k_anonymity",
                        status=CertificateStatus.COMPLETED,
                        hash_sha256="a1b2c3d4e5f6...",
                        certificate_identifier=str(uuid.uuid4()),
                        owner_user_id=client.id,
                    )
                )
                db.add(
                    Certificate(
                        dataset_id=ds_complete.id,
                        dataset_name=ds_complete.title,
                        certificate_type=CertificateType.DELETION,
                        algorithm=None,
                        status=CertificateStatus.COMPLETED,
                        hash_sha256="f6e5d4c3b2a1...",
                        certificate_identifier=str(uuid.uuid4()),
                        owner_user_id=client.id,
                    )
                )

            # Simple Orphan (Client)
            result = await db.execute(select(Certificate).where(Certificate.dataset_name == "Deleted Legacy Dataset"))
            if not result.scalar_one_or_none():
                db.add(
                    Certificate(
                        dataset_id=None,
                        dataset_name="Deleted Legacy Dataset",
                        certificate_type=CertificateType.ANONYMIZATION,
                        algorithm="differential_privacy",
                        status=CertificateStatus.COMPLETED,
                        hash_sha256="999888...",
                        certificate_identifier=str(uuid.uuid4()),
                        owner_user_id=client.id,
                    )
                )

            # Data volume to test Search and Sorting (Client)
            demo_datasets = [
                ("Demographic Census 2026", "differential_privacy"),
                ("Health Survey", "proportional"),
                ("School Mapping", "structure_aware"),
            ]
            for title, algo in demo_datasets:
                res = await db.execute(select(Dataset).where(Dataset.title == title))
                if not res.scalar_one_or_none():
                    ds = Dataset(
                        title=title,
                        abstract="Demo data.",
                        description="Demo data for UI.",
                        keywords=["demo", "presentation", "ui"],
                        keywords_number=3,
                        owners_number=1,
                        uploaded_by_user_id=client.id,
                        is_deleted=False,
                        status=DatasetStatus.PROCESSED,
                        anonymization_algorithm=algo,
                    )
                    db.add(ds)
                    await db.flush()
                    db.add(
                        Certificate(
                            dataset_id=ds.id,
                            dataset_name=ds.title,
                            certificate_type=CertificateType.ANONYMIZATION,
                            algorithm=algo,
                            status=CertificateStatus.COMPLETED,
                            hash_sha256="hash...",
                            certificate_identifier=str(uuid.uuid4()),
                            owner_user_id=client.id,
                        )
                    )

            # Collision Test (Client Orphan Twins)
            res_orphan = await db.execute(select(Certificate).where(Certificate.dataset_name == "Deleted Twin Demo"))
            if not res_orphan.scalars().first():
                orphans = [
                    Certificate(
                        certificate_type=CertificateType.ANONYMIZATION,
                        dataset_id=None,
                        dataset_name="Deleted Twin Demo",
                        algorithm="k_anonymity",
                        hash_sha256="h1",
                        certificate_identifier=str(uuid.uuid4()),
                        owner_user_id=client.id,
                        status=CertificateStatus.COMPLETED,
                    ),
                    Certificate(
                        certificate_type=CertificateType.DELETION,
                        dataset_id=None,
                        dataset_name="Deleted Twin Demo",
                        algorithm=None,
                        hash_sha256="h2",
                        certificate_identifier=str(uuid.uuid4()),
                        owner_user_id=client.id,
                        status=CertificateStatus.COMPLETED,
                    ),
                    Certificate(
                        certificate_type=CertificateType.ANONYMIZATION,
                        dataset_id=None,
                        dataset_name="Deleted Twin Demo",
                        algorithm="differential_privacy",
                        hash_sha256="h3",
                        certificate_identifier=str(uuid.uuid4()),
                        owner_user_id=client.id,
                        status=CertificateStatus.COMPLETED,
                    ),
                ]
                db.add_all(orphans)

            await db.commit()
            logger.info("Certificate test data successfully seeded!")

            logger.warning(
                "WARNING: Default users seeded with weak passwords. Do NOT use this in production environments."
            )

    except Exception:
        sys.exit(1)


if __name__ == "__main__":
    asyncio.run(seed())
